"""LP camera-colour policy: diagonal calibration and linked-stretch qualification.

Optional palettes remain separate. No SSSC matrix fit or neutral-green target.
Scientific imports/engines are lazy; pure numerical contracts are testable offline.
"""
from __future__ import annotations

import csv
import hashlib
from pathlib import Path
import tempfile
import shutil

import numpy as np

MIN_SPCC_STARS = 100
MAX_RATIO_ERROR = .05
MAX_EXTRACTION_ERROR = .001
# Henry decides this residual-risk publication policy at merge (#1329).
ALLOW_SPCC_ONLY_PUBLICATION = True


def valid_gains(gains):
    g = np.asarray(gains, dtype=float)
    if g.shape != (3,) or not np.isfinite(g).all() or np.any(g <= 0):
        raise ValueError('three finite positive LP gains required')
    return g/g[0]


def colour_ratios(gains):
    g = valid_gains(gains)
    return np.array([g[1], g[2]/g[1]])


def choose_gains(primary, xp, n_stars, *, factors=None, internal_ok=False):
    """Fail closed; the camera model is never a calibration authority."""
    receipt = {'method':'lp_calibration_unavailable', 'tier':'REFUSED',
               'publication_eligible':False, 'n_stars':n_stars,
               'xp_diagonal_fit':xp, 'fallback_reason':None}
    try:
        g = valid_gains(primary)
        receipt['spcc_gains'] = g.tolist()
        own = valid_gains(factors)
        receipt['spcc_factors'] = own.tolist()
        extraction = float(np.max(abs(g/own-1)))
        receipt['extraction_relative_error'] = extraction
        if not internal_ok or type(n_stars) is not int or n_stars < MIN_SPCC_STARS:
            raise ValueError('SPCC internal checks failed or fewer than 100 fitted stars')
        if extraction > MAX_EXTRACTION_ERROR+1e-12:
            raise ValueError('SPCC factors/extraction disagree above 0.1%')
        if not isinstance(xp, dict) or 'qualified' not in xp or xp.get('exception'):
            raise ValueError('XP qualification receipt missing')
        if xp['qualified'] is True:
            errors = abs(colour_ratios(g)/colour_ratios(xp['gains'])-1)
            receipt['ratio_relative_errors'] = errors.tolist()
            if np.any(errors > MAX_RATIO_ERROR+1e-12):
                raise ValueError('SPCC/qualified XP disagree above 5% on G/R or B/G')
            tier = 'QUALIFIED'
        elif xp['qualified'] is False and xp.get('reasons'):
            tier = 'SPCC_ONLY'
        else:
            raise ValueError('invalid XP qualification receipt')
        eligible = tier == 'QUALIFIED' or ALLOW_SPCC_ONLY_PUBLICATION
        receipt.update(method='spcc_narrowband', tier=tier,
                       publication_eligible=eligible,
                       confirmation='XP-confirmed' if tier == 'QUALIFIED' else 'XP-unconfirmed')
        if not eligible:
            receipt['fallback_reason'] = 'SPCC_ONLY publication policy disabled'
        return g, receipt
    except (TypeError, ValueError, KeyError) as exc:
        receipt['fallback_reason'] = str(exc)
        return None, receipt


def g2v_reference():
    """Installed energy SED -> photon SED; no reference samples are shipped."""
    import setiastro
    from astropy.io import fits
    package = Path(setiastro.__file__).parent if getattr(setiastro, '__file__', None) else Path(next(iter(setiastro.__path__)))
    path = package/'data/SASP_data.fits'
    with fits.open(path, memmap=False) as h:
        d = h['G2V'].data
        wave, energy = (np.asarray(d[n], float) for n in d.columns.names[:2])
    if wave.max() < 2000:
        wave = wave*10
    photon = wave*energy
    if not np.isfinite(photon).all() or photon.max() <= 0 or np.any(photon < 0):
        raise ValueError('invalid installed G2V energy SED')
    return wave, energy, {'name':'G2V photon flux', 'source_sha256':_sha256(path),
        'conversion':'F_lambda energy per Angstrom times wavelength; normalized photon flux',
        'spectrum':','.join(f'{v:.12g}' for pair in zip(wave/10, photon/photon.max()) for v in pair)}


def qualify_xp_samples(measured, predicted, model, positions):
    """Matched, unsaturated samples only. Subsets test photometry systematics."""
    m, p = np.asarray(measured, float), np.asarray(predicted, float)
    xy = np.asarray(positions, float)
    if m.shape != p.shape or m.ndim != 2 or m.shape[1] != 3 or xy.shape != (len(m),2):
        raise ValueError('invalid XP sample arrays')
    good = np.isfinite(m).all(axis=1) & np.isfinite(p).all(axis=1) & (m>0).all(axis=1) & (p>0).all(axis=1) & np.isfinite(xy).all(axis=1)
    m,p,xy=m[good],p[good],xy[good]
    receipt={'qualified':False, 'n_stars':len(m), 'reasons':[]}
    if len(m) < 100:
        receipt['reasons'].append('fewer than 100 clean matched XP stars')
        return receipt
    ratio=(m/m[:,:1])/(p/p[:,:1])
    def fit(indices):
        return valid_gains(valid_gains(model)/np.median(ratio[indices],axis=0))
    gains=fit(np.arange(len(m)))
    # Compare both ratios between disjoint halves, not against the pooled fit.
    splits={'brightness':m[:,0], 'spatial_x':xy[:,0], 'spatial_y':xy[:,1],
            'colour':p[:,2]/p[:,0]}
    receipt.update(gains=gains.tolist(), subset_relative_errors={})
    for name, values in splits.items():
        halves=np.array_split(np.argsort(values),2)
        err=abs(colour_ratios(fit(halves[0]))/colour_ratios(fit(halves[1]))-1)
        receipt['subset_relative_errors'][name]=err.tolist()
        if np.any(err > MAX_RATIO_ERROR+1e-12):
            receipt['reasons'].append(name+' subsets disagree above 5%')
    receipt['qualified']=not receipt['reasons']
    return receipt


def xp_qualification(path):
    from nas_server import xp_stars as xp
    try:
        res=xp.gather_calibration_stars(path, max_n=600, return_image=True)
        if not res['ok']:
            return {'qualified':False, 'reasons':[res.get('error','XP unavailable')], 'counts':res.get('counts',{})}
        wl=np.arange(3800.,7200.,5.)
        wave,energy,white=g2v_reference()
        curves=np.array(xp.load_throughput_curves(xp.SSSC_CURVES_BROADBAND,wl))*xp.load_native_seestar_lp_curve(wl)
        response=np.trapezoid(curves*np.interp(wl,wave,energy,left=0,right=0)*wl,wl,axis=1)
        model=valid_gains(response[0]/response)
        measured=[];predicted=[];positions=[];saturated=0
        image=res['image']
        for star in res['stars']:
            x,y=star['x'],star['y'];r=int(np.ceil(star['ap_r']))
            patch=image[max(0,int(y)-r):int(y)+r+1,max(0,int(x)-r):int(x)+r+1]
            if patch.size == 0 or np.any(patch>=.98):
                saturated+=1
                continue
            sed=np.interp(wl,star['xp_wl_nm']*10,star['xp_flux'],left=0,right=0)
            measured.append([star[c+'_meas'] for c in 'RGB'])
            predicted.append(np.trapezoid(curves*sed*wl,wl,axis=1))
            positions.append([x,y])
        if not measured:
            return {'qualified':False,'reasons':['no clean XP stars after saturation/spectra rejection'], 'saturated_excluded':saturated, 'counts':res['counts']}
        receipt=qualify_xp_samples(measured,predicted,model,positions)
        receipt.update(counts=res['counts'],saturated_excluded=saturated,
                       white_reference={k:v for k,v in white.items() if k!='spectrum'},
                       curve_names=xp.SSSC_CURVES_BROADBAND,lp_sha256=_sha256(xp.NATIVE_LP_CURVE_PATH))
        return receipt
    except Exception as exc:
        return {'qualified':False,'exception':True,'reasons':['XP qualification exception: '+str(exc)]}


def physics_gains():
    """Diagnostic photon G2V through S50 Bayer x native-LP curves, R=1.

    The installed SASpro reference is a runtime dependency, never copied/shipped.
    Missing/nonfinite response is unavailable diagnostic, never identity gains.
    """
    import setiastro
    from astropy.io import fits
    from nas_server import xp_stars
    wl = np.arange(3800., 7200., 5.)
    lp = xp_stars.load_native_seestar_lp_curve(wl)
    curves = xp_stars.load_throughput_curves(xp_stars.SSSC_CURVES_BROADBAND, wl)
    package = Path(setiastro.__file__).parent if getattr(setiastro, '__file__', None) else Path(next(iter(setiastro.__path__)))
    reference = package/'data/SASP_data.fits'
    with fits.open(reference, memmap=False) as h:
        d = h['G2V'].data
        wave = np.asarray(d[d.columns.names[0]], float)
        flux = np.asarray(d[d.columns.names[1]], float)
    if wave.max() < 2000:
        wave = wave*10
    white = np.interp(wl, wave, flux, left=0, right=0)
    response = np.array([np.trapezoid(white*wl*t*lp, wl) for t in curves])
    return valid_gains(response[0]/response)


def apply_sky_relative_gains(data, gains, *, support_mask=None):
    """Calibrate signal around a declared background, retaining a neutral pedestal.

    Production calibration supplies one frozen reference support. It is a
    display-background assumption, not measured physical sky. The optional
    mask-free numerical helper retains its declared legacy channel-p8 rule.
    Apply the same rule to primary and model gains, before nonlinear processing.
    No clipping or matrix mixing is hidden in this affine boundary.
    """
    a = np.asarray(data, dtype=np.float64)
    g = valid_gains(gains)
    sky = (np.median(a[:,support_mask],axis=1) if support_mask is not None
           else np.percentile(a, 8., axis=(1, 2)))
    reference = float(np.dot(sky, [.2126, .7152, .0722]))
    out = (a-sky[:, None, None])*g[:, None, None]+reference
    if not np.isfinite(out).all() or np.any(out < 0):
        raise ValueError('LP sky-relative gains produced invalid/negative science')
    common = max(1., float(out.max()))
    out /= common
    return out, {'policy': 'lp-shared-support-gains-v2',
                 'support_kind':'darkest_luminance' if support_mask is not None else 'legacy_channel_percentile',
                 'sky_before': sky.tolist(), 'sky_reference': reference,
                 'sky_after': (np.median(out[:,support_mask],axis=1) if support_mask is not None
                               else np.percentile(out,8,axis=(1,2))).tolist(),
                 'common_scale': 1/common,
                 'physical_blank_sky_estimate': False}


def _diagonal_fit(before, after, *, receipt=None):
    if before.shape != after.shape or not np.isfinite(after).all():
        raise ValueError('SPCC output grid/range unavailable')
    gains=[]
    for a,b in zip(before,after):
        x=a.ravel()[::max(1,a.size//100000)];y=b.ravel()[::max(1,b.size//100000)]
        design=np.stack([x,np.ones_like(x)],axis=1)
        if np.ptp(x) <= 1e-9:
            raise ValueError('SPCC gain fit has constant input')
        coef=np.linalg.lstsq(design,y,rcond=None)[0]
        residual=np.sqrt(np.mean((design@coef-y)**2))
        if residual > max(1e-7,float(np.std(y))*1e-3):
            raise ValueError('SPCC is not an adequately diagonal affine transform')
        if receipt is not None:
            receipt.append({'slope':float(coef[0]),'intercept':float(coef[1]),
                            'rms':float(residual),'rms_limit':max(1e-7,float(np.std(y))*1e-3)})
        gains.append(float(coef[0]))
    return valid_gains(gains)


def _solve_copy(source, path, flipped, position_hint=None):
    from nas_server import seti_astro as sa
    from astropy.io import fits
    from astropy.wcs import WCS
    data, header = sa._load_fits(source)
    if flipped:
        data=data[:,::-1,:]
    if position_hint is not None:
        # Catalog seed only, never inherited WCS proof. Fresh ASTAP must solve.
        header['RA'],header['DEC'] = position_hint
    sa._save_fits(data,header,path)
    result = {'ok':False}
    solve_attempts = []
    for pixel_scale in (2.374, 1.187, 4.748):
        result=sa.astap_solve(path, fov_deg=data.shape[-2]*pixel_scale/3600, require_fresh=True)
        solve_attempts.append({'pixel_scale':pixel_scale, 'ok':bool(result.get('ok')),
                               'error':result.get('error'), 'elapsed_s':result.get('elapsed_s')})
        if result.get('ok'):
            break
    if not result.get('ok'):
        import json
        raise ValueError('fresh ASTAP solution unavailable: '+json.dumps(solve_attempts))
    with fits.open(path,mode='update',memmap=False) as h:
        w=WCS(h[0].header,naxis=2)
        if not w.has_celestial:
            raise ValueError('ASTAP produced no celestial solution')
        matrix=w.pixel_scale_matrix
        scale=float(np.sqrt(abs(np.linalg.det(matrix)))*3600)
        if not .3 < scale < 30:
            raise ValueError('ASTAP pixel scale outside supported camera range')
        for key in list(h[0].header):
            if key.startswith(('PC1_','PC2_','CD1_','CD2_','CDELT','CROTA')):
                h[0].header.remove(key,remove_all=True,ignore_missing=True)
        for i in range(2):
            for j in range(2):h[0].header[f'CD{i+1}_{j+1}']=float(matrix[i,j])
        solved_header = h[0].header.copy()
    if flipped:
        solved_header['CRPIX2'] = data.shape[-2]+1-float(solved_header['CRPIX2'])
        solved_header['CD1_2'] = -float(solved_header['CD1_2'])
        solved_header['CD2_2'] = -float(solved_header['CD2_2'])
    return data,scale,solved_header


def orientation_check(path):
    """Probe on a disposable copy; never repair away contradictory evidence."""
    import shutil
    from nas_server import xp_stars
    with tempfile.TemporaryDirectory(prefix='lp-orientation-',dir=Path(path).parent) as folder:
        probe=Path(folder)/'probe.fit'
        shutil.copyfile(path,probe)
        result=xp_stars.verify_and_repair_wcs(probe)
    return {**result,'mismatch':result.get('applied') is True,
            'role':'contradiction check; absent XP is not proof of orientation'}


def calibrate(input_path,output_path,target='',*,frozen_support=None,pi_caller='production'):
    """Scratch-only PI trial(s); apply validated diagonal gains to original grid.

    A near-zero-match drizzled trial may retry flipped rows, freshly re-solved.
    The final is always rebuilt on the original input grid, never left flipped.
    """
    from nas_server import seti_astro as sa
    from nas_server.pixinsight import run_postprocess
    evidence={'tier':'REFUSED','publication_eligible':False,'method':'lp_calibration_unavailable'}
    method_failure = None
    receipts = Path(output_path).with_suffix('.calibration')
    receipts.mkdir(parents=True, exist_ok=True)
    try:
        original,header=sa._load_fits(input_path)
        if original.ndim != 3 or original.shape[0] != 3 or not np.isfinite(original).all() or np.any(original < 0):
            raise ValueError('LP calibration requires finite nonnegative RGB')
        support=frozen_support or freeze_support(input_path,Path(output_path).with_suffix(".lp_support.npz"))
        if support['source_sha256'] != _sha256(input_path):
            raise ValueError('LP calibration input differs from frozen post-BGE source')
        support_mask=_support_mask(support,original.shape[1:])
        try:
            physics=physics_gains().tolist()
        except Exception as exc:
            physics={'unavailable':str(exc)}
        _,_,white=g2v_reference()
        white_receipt={k:v for k,v in white.items() if k!='spectrum'}
        position_hint=_target_hint(target)
        primary=None;n_stars=0;flipped_used=False;trials=[];fresh_wcs=False
        factors=None;xp_receipt=None;internal_ok=False
        evidence.update(support=support, input_path=str(input_path),
                        input_sha256=_sha256(input_path), white_reference=white_receipt,
                        thresholds={'min_spcc_stars':MIN_SPCC_STARS,
                                    'max_extraction_error':MAX_EXTRACTION_ERROR,
                                    'max_ratio_error':MAX_RATIO_ERROR})
        # The unchanged post-BGE FITS carries the complete header and WCS.
        header.totextfile(receipts/'post_bge_header.txt', overwrite=True)
        evidence['receipt_dir'] = str(receipts)
        with tempfile.TemporaryDirectory(prefix='lp-spcc-',dir=Path(output_path).parent) as folder:
            root=Path(folder)
            for flipped in (False,True):
                # A primary and its qualifying star count belong to one completed
                # fit. An attempted retry invalidates the previous candidate.
                primary=None;n_stars=0;flipped_used=False
                trial_n_stars=0
                trial=root/('flipped.fit' if flipped else 'original.fit');cal=root/('flipped-cal.fit' if flipped else 'original-cal.fit')
                report=root/('flipped-report' if flipped else 'original-report');report.mkdir()
                try:
                    before,scale,header=_solve_copy(input_path,trial,flipped,position_hint)
                    fresh_wcs=True
                    orientation=orientation_check(trial)
                    trials.append({'flipped':flipped,'orientation':orientation})
                    if orientation['mismatch']:
                        raise ValueError('SPCC plate solution orientation mismatch')
                    spcc_params = dict(spcc=True,spcc_lp_filter=True,spcc_report_dir=str(report),
                        spcc_white_spectrum=white['spectrum'],color_calibration=False,
                        gradient_correction=False,mlt=False,tgv=False,bxt=False,nxt=False,cms=False,
                        timeout=300,pi_caller=pi_caller)
                    evidence['spcc_parameters'] = spcc_params
                    try:
                        result=run_postprocess(target=target or 'lp-spcc',input_fits=str(trial),
                            output_path=str(cal),**spcc_params)
                    except Exception as engine_error:
                        method_failure = str(engine_error)
                        raise
                    if not result.get('ok'):
                        method_failure = result.get('error') or 'SPCC engine failed'

                    csvs=list(report.glob('*data*.csv'))
                    # Preserve the engine outcome before qualifying its receipt.
                    # A missing CSV alone must not hide a PI/SPCC failure.
                    trials.append({'flipped':flipped, 'phase':'spcc_result',
                        'ok':bool(result.get('ok')), 'spcc_failed':bool(result.get('spcc_failed')),
                        'error':result.get('error'), 'log':result.get('log', ''),
                        'report_files':[{'name':p.name, 'bytes':p.stat().st_size,
                                         'sha256':_sha256(p)} for p in sorted(report.iterdir()) if p.is_file()]})
                    if len(csvs)!=1:
                        if not result.get('ok') or result.get('spcc_failed'):
                            raise ValueError('SPCC engine trial failed; see spcc_result diagnostics')
                        raise ValueError('SPCC star-count receipt unavailable/ambiguous')
                    with csvs[0].open() as stream:trial_n_stars=sum(1 for _ in csv.DictReader(stream))
                    trials.append({'flipped':flipped,'n_stars':trial_n_stars,'scale':scale,'star_csv_sha256':_sha256(csvs[0])})
                    if result.get('ok') and not result.get('spcc_failed') and cal.exists():
                        after,_=sa._load_fits(cal)
                        if np.any(after < 0) or np.any(after > 1) or np.any((after == 0) & (before > 0)):
                            raise ValueError('SPCC output clipped or saturated')
                        # A common normalization may put the single brightest pixel
                        # at 1. A plateau with distinct inputs indicates clipping.
                        for channel_in,channel_out in zip(before,after):
                            at_ceiling=channel_in[channel_out == 1]
                            if at_ceiling.size > 1 and np.ptp(at_ceiling) > 1e-7:
                                raise ValueError('SPCC saturation-driven clipping')
                        affine=[]
                        primary,n_stars,flipped_used = _diagonal_fit(before,after,receipt=affine),trial_n_stars,flipped
                        trials.append({'flipped':flipped,'affine':affine,'spcc_factors':result.get('spcc_factors')})
                        factors=result.get('spcc_factors')
                        internal_ok=True
                        xp_receipt=xp_qualification(trial)
                        if n_stars>=MIN_SPCC_STARS:
                            break
                    if flipped or trial_n_stars>=5 or scale>=1.5:
                        break
                except Exception as exc:
                    trials.append({'flipped':flipped,'error':str(exc)})
                    if not isinstance(exc, ValueError):
                        method_failure = str(exc)
                    break  # no unproven orientation retry after missing solve/receipt
                finally:
                    # Keep engine reports/logs and solved header before TemporaryDirectory
                    # removes scratch pixels. Never require a rerun to inspect a refusal.
                    destination = receipts/('flipped' if flipped else 'original')
                    shutil.copytree(report, destination, dirs_exist_ok=True)
                    if trial.exists():
                        from astropy.io import fits
                        fits.getheader(trial).totextfile(destination/'solved_header.txt', overwrite=True)
                    evidence['receipt_paths'] = [str(p) for p in sorted(receipts.rglob('*')) if p.is_file()]
        gains,qualification=choose_gains(primary,xp_receipt,n_stars,factors=factors,internal_ok=internal_ok)
        evidence.update(qualification)
        evidence.update(orientation_trials=trials,white_reference=white_receipt,physics_gains=physics,
                        input_sha256=_sha256(input_path))
        if gains is None or not evidence['publication_eligible']:
            Path(output_path).parent.joinpath('.spcc_failed').write_text('lp calibration unavailable\n')
            return {'ok':False,'error':method_failure or 'calibration unavailable','lp':True,**evidence,
                    'outcome':'failed' if method_failure else 'refused'}
        if not np.isfinite(original).all() or np.any(original < 0):
            raise ValueError('LP calibration input has invalid/negative science')
        out,background=apply_sky_relative_gains(original,gains,support_mask=support_mask)
        sa._save_fits(out.astype('f4'),header,output_path)
        Path(output_path).parent.joinpath('.spcc_failed').unlink(missing_ok=True)
        Path(output_path).parent.joinpath('.sssc_applied').unlink(missing_ok=True)
        evidence.update(gains=gains.tolist(),physics_gains=physics,common_scale=background['common_scale'],background=background,
                        lp=True,support=support,position_hint={'source':'targets_catalog','ra_dec':list(position_hint)} if position_hint else {'source':'input_or_blind'},orientation_trials=trials,row_flip_used=flipped_used and evidence['method']=='spcc_narrowband',output_grid='original',
                        spcc_fell_back=evidence['method']!='spcc_narrowband',
                        white_reference=white_receipt,
                        camera_model='existing S50 Bayer x native LP curves',
                        astrometry='fresh_ASTAP_original_grid' if fresh_wcs else 'unqualified_inherited',
                        xp_diagonal_fit=xp_receipt,
                        input_sha256=_sha256(input_path))
        return {'ok':True,'output_path':str(output_path),**evidence,'outcome':'accepted'}
    except Exception as exc:
        Path(output_path).parent.joinpath('.spcc_failed').write_text('lp calibration unavailable\n')
        return {**evidence,'ok':False,'error':str(exc),'method':'lp_calibration_unavailable','tier':'REFUSED','publication_eligible':False,'lp':True,'outcome':'failed'}


def _sha256(path):
    h=hashlib.sha256()
    with open(path,'rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def require_linked_variant(variant):
    """Refuse unknown or independently shifted stretch adapters for LP."""
    if (variant.get('engine') != 'seti_astro'
            or variant.get('fn') not in {'stat_stretch', 'stf_stretch'}
            or variant.get('params', {}).get('linked') is not True):
        raise ValueError('LP stretch requires an explicitly linked stat/STF adapter')


def stretch_sky_receipt(before_path, after_path, *, support, ordinary=None):
    from nas_server.seti_astro import _load_fits
    if _sha256(support['path']) != support['sha256'] or _sha256(before_path) != support['prepared_sha256']:
        raise ValueError('LP fixed support/input identity mismatch')
    before, _ = _load_fits(before_path)
    after, _ = _load_fits(after_path)
    mask = _support_mask(support,before.shape[1:])
    if before.shape != after.shape or before.ndim != 3 or before.shape[0] != 3 or mask.shape != before.shape[1:]:
        raise ValueError('LP linked stretch grid unavailable')
    if mask.dtype != bool or np.count_nonzero(mask) < 500:
        raise ValueError('LP fixed support unavailable')
    if not np.isfinite(before).all() or not np.isfinite(after).all() or np.any(after < 0):
        raise ValueError('LP linked stretch range unavailable')
    old = np.median(before[:,mask], axis=1)
    new = np.median(after[:,mask], axis=1)
    resolved = bool(np.all(new > 1e-8))
    mismatch = float(np.max(np.abs(new/new[1]-1))) if resolved else None
    old_zeros=np.mean(before[:,mask]<=0,axis=1)
    new_zeros=np.mean(after[:,mask]<=0,axis=1)
    newly_zeroed=np.mean((before[:,mask]>0) & (after[:,mask]<=0),axis=1)
    contract=support.get('display_contract')
    total_limit=contract['support_total_limit'] if contract else .01
    increase_limit=contract['support_new_limit'] if contract else .005
    clipping_ok=bool(np.all(new_zeros<=total_limit) and np.all(newly_zeroed<=increase_limit))
    display=display_receipt(before_path,after_path,support=support,ordinary=ordinary) if contract else None
    if display is not None:clipping_ok=clipping_ok and display['qualified']
    qualified = resolved and mismatch <= .05 and clipping_ok
    return {'qualified':qualified, 'qualification':'fixed-input-support-neutrality',
            'reason':None if qualified else ('LP support clipping refused' if not clipping_ok else 'LP output support cast/unresolved signal'),
            'clipping_qualified':clipping_ok,'zero_increase_limit':increase_limit,'zero_total_limit':total_limit,
            'display_receipt':display,
            'clipping_policy':'lp-stretch-clipping-v2',
            'black_point_boundary':support.get('black_point_boundary'),
            'support_kind':'darkest_luminance','source_sha256':support['source_sha256'],
            'support_sha256':support['sha256'], 'support_pixels':int(mask.sum()),
            'sky_before':old.tolist(), 'sky_after':new.tolist(),
            'input_channel_mad':np.median(np.abs(before[:,mask]-old[:,None]),axis=1).tolist(),
            'max_channel_deviation':mismatch, 'deviation_limit':.05,
            'before_zero_fraction':np.mean(before[:,mask]<=0,axis=1).tolist(),
            'after_zero_fraction':new_zeros.tolist(),
            'newly_zeroed_fraction':newly_zeroed.tolist(),
            'input_sha256':_sha256(before_path), 'output_sha256':_sha256(after_path),
            'physical_blank_sky_estimate':False}


def _target_hint(target):
    """Read existing catalog coordinates, avoiding pre-EQ acquisition spoof hints."""
    if not target:
        return None
    import sqlite3
    from contextlib import closing
    from nas_server.config import settings
    database=Path(settings.get('db_path', str(Path.home()/'seestar_database/astro_data.db'))).expanduser().resolve()
    try:
        with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as conn:
            row=conn.execute('SELECT ra, dec FROM targets WHERE target=?',(target,)).fetchone()
        if row is not None and all(v is not None for v in row):
            ra,dec=map(float,row)
            if np.isfinite([ra,dec]).all() and 0<=ra<360 and -90<=dec<=90:
                return ra,dec
    except (sqlite3.Error,TypeError,ValueError):
        pass
    return None


TILE_DIAGNOSTIC_K = 3.
MAX_OFFSET_FRACTION = .01
MIN_SUPPORT_TILE_PIXELS = 500
MIN_SUPPORT_TILES = 8


def freeze_support(input_path, support_path, *, source_stage="calibration_input"):
    """Freeze one reference region; the recorded stage must match its caller."""
    if Path(input_path).resolve()==Path(support_path).resolve():
        raise ValueError("LP support cannot replace its source")
    if source_stage not in {"calibration_input", "post_background_extraction"}:
        raise ValueError("LP support stage unavailable")
    from nas_server.seti_astro import _load_fits
    data,_ = _load_fits(input_path)
    a=np.asarray(data,dtype=np.float64)
    if a.ndim!=3 or a.shape[0]!=3 or not np.isfinite(a).all() or np.any(a<0):
        raise ValueError('LP support requires finite nonnegative RGB')
    lum=np.einsum('cij,c->ij',a,[.2126,.7152,.0722])
    valid=np.flatnonzero(np.all(a>0,axis=0))
    count=int(np.ceil(.15*len(valid)))
    if count<500:
        raise ValueError('LP fixed support requires at least 500 pixels')
    chosen=valid[np.argsort(lum.ravel()[valid],kind='stable')[:count]]
    mask=np.zeros(lum.size,dtype=bool);mask[chosen]=True;mask=mask.reshape(lum.shape)
    source_sha=_sha256(input_path)
    np.savez_compressed(support_path,mask=mask,source_sha256=np.array(source_sha),source_stage=np.array(source_stage))
    return {'path':str(support_path),'sha256':_sha256(support_path),
            'source_sha256':source_sha,'source_stage':source_stage,
            'support_kind':'darkest_luminance','support_fraction':.15,
            'support_pixels':count,'shape':list(lum.shape)}


def _support_mask(support, shape):
    if _sha256(support['path'])!=support['sha256']:
        raise ValueError('LP fixed support identity mismatch')
    with np.load(support['path'],allow_pickle=False) as frozen:
        mask=frozen['mask']
        source_sha=str(frozen['source_sha256'])
        source_stage=str(frozen['source_stage'])
    if source_sha!=support['source_sha256'] or source_stage!=support.get('source_stage'):
        raise ValueError('LP support provenance unavailable')
    if mask.dtype!=bool or mask.shape!=tuple(shape) or list(shape)!=support['shape'] or mask.sum()<500:
        raise ValueError('LP support grid/size unavailable')
    return mask


def offset_admission(data, mask):
    """Bound a display correction; tile variation is diagnostic, not admission."""
    a=np.asarray(data,dtype=np.float64)
    medians=np.median(a[:,mask],axis=1)
    ref=int(np.argmax(medians));offsets=medians[ref]-medians
    reference=float(medians[ref])
    if not np.isfinite(reference) or reference<=0:
        raise ValueError('LP support reference unresolved')
    tile_offsets=[]
    for rows in np.array_split(np.arange(mask.shape[0]),8):
        for cols in np.array_split(np.arange(mask.shape[1]),8):
            if not len(rows) or not len(cols):continue
            tile=a[:,rows[0]:rows[-1]+1,cols[0]:cols[-1]+1]
            keep=mask[rows[0]:rows[-1]+1,cols[0]:cols[-1]+1]
            if keep.sum()<MIN_SUPPORT_TILE_PIXELS:continue
            # Paired colour differences, not independent tile selection by channel.
            paired=tile[ref,None]-tile
            tile_offsets.append(np.median(paired[:,keep],axis=1))
    identity=bool(np.all(offsets==0))
    enough=len(tile_offsets)>=MIN_SUPPORT_TILES
    means=np.mean(tile_offsets,axis=0) if tile_offsets else np.zeros(3)
    sd=np.std(tile_offsets,axis=0,ddof=1) if len(tile_offsets)>1 else np.zeros(3)
    same_sign=np.all(np.asarray(tile_offsets)>=0,axis=0) if tile_offsets else np.zeros(3,dtype=bool)
    uniform=(offsets==0)|((means>0)&(means>TILE_DIAGNOSTIC_K*sd)&same_sign)
    # Henry chose neutral darkest-region medians, including real faint colour.
    # Tile structure cannot identify physical sky and does not veto a constant.
    capped=offsets<=MAX_OFFSET_FRACTION*reference
    admitted=identity or (enough and bool(np.all(capped)))
    reason=('identity' if identity else 'admitted' if admitted else
            'insufficient_support_tiles' if not enough else
            'offset_ceiling')
    return offsets if admitted else np.zeros(3), {
        'admitted':admitted,'admission_reason':reason,'channel_medians':medians.tolist(),
        'requested_offsets':offsets.tolist(),'reference_channel':ref,
        'reference_median':reference,'usable_tiles':len(tile_offsets),
        'tile_offset_mean':means.tolist(),'tile_offset_sd':sd.tolist(),
        'tile_variation_is_diagnostic':True,
        'tile_uniformity_diagnostic':uniform.tolist(),
        'tile_same_sign':same_sign.tolist(),'uniformity_k':TILE_DIAGNOSTIC_K,
        'max_offset_fraction':MAX_OFFSET_FRACTION,
        'min_tile_pixels':MIN_SUPPORT_TILE_PIXELS,'min_tiles':MIN_SUPPORT_TILES}



def support_blackpoint(data, mask, *, percentile=.1):
    """Input-only lower order statistic; no output-dependent reselection."""
    values = np.min(np.asarray(data, dtype=np.float32)[:, mask], axis=0)
    positive = values[values > 0]
    if positive.size < 500 or not np.isfinite(values).all():
        raise ValueError('LP black point requires positive finite support')
    qs = np.percentile(positive, [.01, .1, .5], method='lower')
    if percentile not in (.1,10.):raise ValueError('unknown LP display percentile')
    selected=np.percentile(positive,percentile,method='lower')
    ceiling = float(np.nextafter(np.float32(selected), np.float32(-np.inf)))
    if not 0 <= ceiling < 1:
        raise ValueError('LP black point ceiling unavailable')
    lum = np.einsum('cn,c->n', np.asarray(data)[:, mask], [.2126,.7152,.0722])
    median = float(np.median(lum))
    mad = float(np.median(np.abs(lum-median)))
    distance = (median-ceiling)/mad if mad > 0 else None
    return {'policy':'lp-support-blackpoint-v2', 'black_point_ceiling':ceiling,
            'selected_percentile':percentile,
            'support_min_positive':float(positive.min()),
            'support_p001':float(qs[0]), 'support_p01':float(qs[1]),
            'support_p05':float(qs[2]), 'quantile_method':'lower',
            'ceiling_distance_mad':distance,
            'heavy_tail_warning':bool(distance is not None and distance > 12),
            'positive_minimum_pixels':int(positive.size)}

def prepare_stretch_input(input_path, output_path, *, frozen_support):
    """Reuse calibration support; apply only a qualified constant median offset."""
    from nas_server.seti_astro import _load_fits, _save_fits
    if Path(input_path).resolve()==Path(output_path).resolve():
        raise ValueError('LP preparation requires a separate output')
    data,header=_load_fits(input_path);a=np.asarray(data,dtype=np.float64)
    if a.ndim!=3 or a.shape[0]!=3 or not np.isfinite(a).all() or np.any(a<0) or np.any(a>1):
        raise ValueError('LP stretch input requires finite RGB in unit range')
    mask=_support_mask(frozen_support,a.shape[1:])
    applied,admission=offset_admission(a,mask)
    corrected=a+applied[:,None,None]
    # One float32 epsilon: only samples already numerically saturated may
    # overflow a qualified additive offset. Unsaturated overflow stays fatal.
    saturation_epsilon=float(np.finfo(np.float32).eps)
    overflow=corrected>1
    if np.any(overflow & (a < 1-saturation_epsilon)):
        raise ValueError('LP offset equalization would exceed unit range')
    saturated_clip_counts=np.count_nonzero(overflow,axis=(1,2)).tolist()
    corrected[overflow]=1
    _save_fits(corrected.astype('f4'),header,output_path)
    boundary = support_blackpoint(corrected.astype('f4'), mask)
    descriptor={**frozen_support,'prepared_sha256':_sha256(output_path),
                'black_point_boundary':boundary}
    return {'output_path':str(output_path),'support':descriptor,
            'input_sha256':_sha256(input_path),'policy':'lp-shared-support-median-v2',
            'status':'equalized' if admission['admitted'] else 'offset_refused',
            'saturation_epsilon':saturation_epsilon,
            'saturated_clip_counts':saturated_clip_counts,
            'channel_offsets':applied.tolist(),'support_kind':'darkest_luminance',
            'physical_blank_sky_estimate':False,'black_point_boundary':boundary,**admission}


def background_clip_receipt(before_path, after_path):
    from nas_server.seti_astro import _load_fits
    before,_ = _load_fits(before_path)
    after,_ = _load_fits(after_path)
    if before.shape != after.shape or before.ndim != 3 or before.shape[0] != 3:
        raise ValueError('LP background correction grid mismatch')
    if not np.isfinite(before).all() or not np.isfinite(after).all():
        raise ValueError('LP background correction range unavailable')
    old = np.mean(before <= 0, axis=(1,2))
    new = np.mean(after <= 0, axis=(1,2))
    qualified = bool(np.all(new <= .01) and np.all(new-old <= .001))
    return {'qualified':qualified, 'before_zero_fraction':old.tolist(),
            'after_zero_fraction':new.tolist(), 'increase_limit':.001,
            'total_limit':.01, 'input_sha256':_sha256(before_path),
            'output_sha256':_sha256(after_path)}


def qualify_background_result(result, before_path, after_path):
    """Reject a candidate without changing its original input or relaxing vetoes."""
    if not result.get('ok') or not Path(after_path).exists():
        return result
    try:
        receipt = background_clip_receipt(before_path, after_path)
    except Exception as exc:
        receipt = {'qualified':False, 'error':str(exc)}
    return {**result, 'ok':bool(receipt['qualified']), 'lp_clip_gate':receipt,
            **({} if receipt['qualified'] else {'error':'LP background clipping refused'})}


def _display_digest(value):
    import json
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def prepare_display_contract(preparation,classification,*,object_type,target_arcmin=None):
    """Freeze Henry-ratified display regions/policy before any candidate exists."""
    from nas_server.seti_astro import _load_fits
    # Henry6718245416: the detector's catalogue-size veto is definite evidence
    # for non-frame-fill, unlike unsupported types or failed pixel measurements.
    size=classification.get('small_target_arcmin')
    small=(classification.get('eligible') is False and classification.get('frame_fill') is False
           and not isinstance(size,bool) and isinstance(size,(int,float)) and np.isfinite(size)
           and not isinstance(target_arcmin,bool) and isinstance(target_arcmin,(int,float))
           and np.isfinite(target_arcmin) and 0<target_arcmin<30
           and size==round(target_arcmin,1))
    if not small:
        if classification.get('eligible') is not True or type(classification.get('frame_fill')) is not bool:
            raise ValueError('LP display classifier unavailable/ineligible/ambiguous')
        for key in ('structure_over_noise','separation_frac','coverage'):
            value=classification.get(key)
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not np.isfinite(value):
                raise ValueError('LP display classifier evidence incomplete')
    path=Path(preparation['output_path']);support=dict(preparation['support'])
    if _sha256(path)!=support['prepared_sha256']:
        raise ValueError('LP display input changed before freeze')
    data,_=_load_fits(path);mask=_support_mask(support,data.shape[1:])
    lum=np.einsum('cij,c->ij',data,[.2126,.7152,.0722])
    lower=float(np.percentile(lum[mask],99.9));upper=float(np.percentile(lum,95))
    roi=(~mask)&(lum>lower)&(lum<upper)
    if np.count_nonzero(roi)<500 or np.count_nonzero(~mask)<500:
        raise ValueError('LP fixed faint/outside support unavailable')
    regions=path.with_name(path.stem+'_display_regions.npz')
    with regions.open('xb') as stream:
        np.savez_compressed(stream,faint_roi=roi,prepared_sha256=np.array(support['prepared_sha256']))
    filled=classification['frame_fill'];percentile=10. if filled else .1
    boundary=support_blackpoint(data,mask,percentile=percentile)
    contract={'policy':'lp-ratified-framefill-display-v1','frame_fill':filled,
        'classification':dict(classification),'classification_basis':'catalogue_small_target' if small else 'pixel_detector',
        'classifier_source_sha256':preparation['input_sha256'],
        'classifier_code_sha256':_sha256(Path(__file__).with_name('auto_process.py')),
        'policy_code_sha256':_sha256(__file__),
        'classifier_inputs':{'object_type':object_type,'target_arcmin':target_arcmin},
        'prepared_sha256':support['prepared_sha256'],'support_sha256':support['sha256'],
        'regions_path':str(regions),'regions_sha256':_sha256(regions),
        'faint_roi_pixels':int(roi.sum()),'faint_roi_lower':lower,'faint_roi_upper':upper,
        'faint_roi_rule':'outside support; input luminance>support p99.9 and<global p95',
        'support_new_limit':.10 if filled else .005,'support_total_limit':.10 if filled else .01,
        'image_new_limit':.02 if filled else .005,'image_total_limit':.025 if filled else .01,
        'outside_new_limit':.005 if filled else None,'faint_roi_new_limit':.001 if filled else None,
        'contrast_ratio_floor':.50,'contrast_stage':'stretch_only_matched_ordinary_control',
        'min_region_pixels':500,'physical_blank_sky_estimate':False,
        'black_point_boundary':boundary,'final_acceptance':'Henry_full_resolution_blind',
        'ratification':'Henry issue1284 comment6708462310, ratified Relay4864'}
    contract['sha256']=_display_digest(contract)
    support.update({'display_contract':contract,'black_point_boundary':boundary})
    return {**preparation,'support':support,'black_point_boundary':boundary,'display_contract':contract}


def _display_regions(before,support):
    contract=support['display_contract']
    if contract['sha256']!=_display_digest({k:v for k,v in contract.items() if k!='sha256'}):
        raise ValueError('LP display contract changed')
    if support['black_point_boundary']!=contract['black_point_boundary']:
        raise ValueError('LP display boundary changed')
    if contract['classifier_code_sha256']!=_sha256(Path(__file__).with_name('auto_process.py')) or contract['policy_code_sha256']!=_sha256(__file__):
        raise ValueError('LP display implementation changed after freeze')
    if contract['prepared_sha256']!=support['prepared_sha256'] or contract['support_sha256']!=support['sha256']:
        raise ValueError('LP display support/input binding mismatch')
    if _sha256(contract['regions_path'])!=contract['regions_sha256']:
        raise ValueError('LP display region identity mismatch')
    with np.load(contract['regions_path'],allow_pickle=False) as frozen:
        roi=frozen['faint_roi'].copy()
        if str(frozen['prepared_sha256'].item())!=support['prepared_sha256']:
            raise ValueError('LP display ROI input mismatch')
    mask=_support_mask(support,before.shape[1:])
    if roi.dtype!=bool or roi.shape!=mask.shape or np.any(roi&mask) or roi.sum()<500:
        raise ValueError('LP faint ROI unavailable or inconsistent')
    return contract,mask,roi


def display_receipt(before_path,after_path,*,support,ordinary=None,stage='stretch'):
    """Per-region harm gates; final contrast is recorded, not stage-mismatched."""
    from nas_server.seti_astro import _load_fits
    if stage not in {'stretch','final'}:raise ValueError('unknown LP display stage')
    if _sha256(before_path)!=support['prepared_sha256']:
        raise ValueError('LP prepared input changed')
    before,_=_load_fits(before_path);after,_=_load_fits(after_path)
    if before.shape!=after.shape or not np.isfinite(after).all() or np.any(after<0):
        raise ValueError('LP display output grid/range unavailable')
    contract,mask,roi=_display_regions(before,support)
    regions={'support':mask,'image':np.ones_like(mask),'outside_support':~mask,'faint_roi':roi}
    stats={}
    for name,selected in regions.items():
        stats[name]={'pixels':int(selected.sum()),
            'newly_zeroed_fraction':np.mean((before[:,selected]>0)&(after[:,selected]<=0),axis=1).tolist(),
            'total_zero_fraction':np.mean(after[:,selected]<=0,axis=1).tolist()}
    gates={
        'support':bool(np.all(np.array(stats['support']['newly_zeroed_fraction'])<=contract['support_new_limit']) and np.all(np.array(stats['support']['total_zero_fraction'])<=contract['support_total_limit'])),
        'image':bool(np.all(np.array(stats['image']['newly_zeroed_fraction'])<=contract['image_new_limit']) and np.all(np.array(stats['image']['total_zero_fraction'])<=contract['image_total_limit']))}
    if contract['frame_fill']:
        gates['outside_support']=bool(np.all(np.array(stats['outside_support']['newly_zeroed_fraction'])<=contract['outside_new_limit']))
        gates['faint_roi']=bool(np.all(np.array(stats['faint_roi']['newly_zeroed_fraction'])<=contract['faint_roi_new_limit']))
    lum=np.einsum('cij,c->ij',after,[.2126,.7152,.0722])
    contrast=float(np.median(lum[roi])-np.median(lum[mask]))
    control_contrast=None;ratio=None;control_receipt=None
    if stage=='stretch':
        if not ordinary or ordinary.get('input_sha256')!=support['prepared_sha256'] or _sha256(ordinary['path'])!=ordinary['sha256']:
            raise ValueError('LP matched ordinary control missing/changed')
        control,_=_load_fits(ordinary['path'])
        if control.shape!=before.shape or not np.isfinite(control).all():
            raise ValueError('LP ordinary control grid/range unavailable')
        control_lum=np.einsum('cij,c->ij',control,[.2126,.7152,.0722])
        control_contrast=float(np.median(control_lum[roi])-np.median(control_lum[mask]))
        if control_contrast>0:
            ratio=contrast/control_contrast
        gates['contrast']=bool(ratio is not None and np.isfinite(ratio) and ratio>=contract['contrast_ratio_floor'])
        control_receipt=dict(ordinary)
    qualified=all(gates.values())
    return {'qualified':qualified,'stage':stage,'policy':contract['policy'],
            'contract_sha256':contract['sha256'],'regions_sha256':contract['regions_sha256'],
            'support_sha256':support['sha256'],'input_sha256':support['prepared_sha256'],
            'output_sha256':_sha256(after_path),'regions':stats,'gates':gates,
            'faint_contrast':contrast,'ordinary_contrast':control_contrast,'contrast_ratio':ratio,
            'ordinary_control':control_receipt,'contrast_floor':.50 if stage=='stretch' else None,
            'contrast_status':('inconclusive' if stage=='stretch' and ratio is None else 'matched_control' if stage=='stretch' else 'final_diagnostic_Henry_acceptance'),
            'reason':None if qualified else 'LP display '+','.join(k for k,v in gates.items() if not v)+' refused'}


def run_display_stretch(runner,input_path,output_path,*,support,recipe=None):
    """Same runner/args for the control and candidate, differing only by ceiling."""
    control=Path(output_path).with_name(Path(output_path).stem+'_ordinary'+Path(output_path).suffix)
    ordinary=runner(input_path,control,black_point_ceiling=None)
    if not ordinary.get('ok') or not control.exists():
        return {'ok':False,'error':'LP ordinary control unavailable','ordinary_result':ordinary}
    if _sha256(input_path)!=support['prepared_sha256']:
        return {'ok':False,'error':'LP input changed during ordinary control'}
    result=runner(input_path,output_path,black_point_ceiling=support['black_point_boundary']['black_point_ceiling'])
    return {**result,'lp_ordinary_control':{'path':str(control),'sha256':_sha256(control),
        'input_sha256':support['prepared_sha256'],'same_runner_except_ceiling':True,'recipe':recipe,
        'black_point_ceiling':None}}
