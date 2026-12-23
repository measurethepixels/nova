"""Geometry from a fresh solve of the exact public JPEG, never private FITS.

ASTAP's retained JPEG-derived scratch conversion is used only to verify pixel
origin/parity. The .wcs from that same invocation supplies celestial geometry.
"""
from pathlib import Path
import hashlib
import math
import numpy as np
from PIL import Image


def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def jpeg_mapping(jpeg,converted):
    """Refuse ambiguous origins; permit bounded JPEG decoder rounding only."""
    from astropy.io import fits
    with Image.open(jpeg) as image:
        if image.getexif().get(274,1)!=1:raise ValueError('JPEG EXIF orientation unsupported')
        pixels=np.asarray(image.convert('RGB'),dtype=np.float64)
    raw=fits.getdata(converted).astype(np.float64)
    if raw.shape!=(3,*pixels.shape[:2]):raise ValueError('ASTAP decoded grid mismatch')
    # Installed ASTAP JPEG loader expands8-bit samples into16-bit by x256.
    raw=np.moveaxis(raw,0,-1)/256.
    candidates=[]
    for vertical in (False,True):
        for horizontal in (False,True):
            candidate=pixels[::-1 if vertical else 1,::-1 if horizontal else 1]
            rmse=float(np.sqrt(np.mean((raw-candidate)**2)))
            candidates.append((rmse,vertical,horizontal))
    candidates.sort()
    best,runner=candidates[:2]
    if not math.isfinite(best[0]) or best[0]>1 or runner[0]<max(5*best[0],1):
        raise ValueError('JPEG pixel mapping unavailable or ambiguous')
    return {'flip_y':best[1],'flip_x':best[2],'decoder_rmse_8bit':best[0],
            'runner_up_rmse_8bit':runner[0],'width':pixels.shape[1],'height':pixels.shape[0]}


def derive(jpeg,wcs_path,converted,reference_centre,*,expected_sha256):
    from astropy.io import fits
    from astropy.wcs import WCS
    from astropy.coordinates import SkyCoord
    import astropy.units as u
    if sha(jpeg)!=expected_sha256:raise ValueError('public JPEG changed')
    mapping=jpeg_mapping(jpeg,converted)
    header=fits.Header.fromfile(wcs_path,sep='',endcard=True,padding=False)
    if (header.get('CTYPE1'),header.get('CTYPE2'))!=('RA---TAN','DEC--TAN'):
        raise ValueError('only fresh TAN geometry is qualified')
    matrix=np.array([[header.get(f'CD{i}_{j}',float('nan')) for j in (1,2)] for i in (1,2)])
    if not np.isfinite(matrix).all() or abs(np.linalg.det(matrix))<1e-16:
        raise ValueError('degenerate celestial geometry')
    if any(k.startswith(('A_', 'B_', 'AP_', 'BP_', 'PV1_', 'PV2_', 'CPDIS', 'DP1', 'DP2', 'D2IM')) for k in header):
        raise ValueError('distorted geometry is unsupported')
    width,height=mapping['width'],mapping['height']
    keep=('CTYPE','CRVAL','CRPIX','CD1_','CD2_','CUNIT','RADESYS','RADECSYS','EQUINOX','LONPOLE','LATPOLE')
    clean=fits.Header({k:v for k,v in header.items() if k.startswith(keep)})
    clean['NAXIS']=2;clean['NAXIS1']=width;clean['NAXIS2']=height
    w=WCS(clean).celestial
    if w.pixel_n_dim!=2 or not np.isfinite(w.pixel_scale_matrix).all() or abs(np.linalg.det(w.pixel_scale_matrix))<1e-16:
        raise ValueError('degenerate celestial geometry')
    def world(x,y):
        if mapping['flip_x']:x=width-1-x
        if mapping['flip_y']:y=height-1-y
        return w.pixel_to_world(x,y).icrs
    centre=world((width-1)/2,(height-1)/2)
    reference=SkyCoord(*reference_centre,unit='deg',frame='icrs')
    separation=float(centre.separation(reference).arcsec)
    if not math.isfinite(separation) or separation>120:raise ValueError('JPEG centre disagrees with qualified image centre')
    corners=[world(x,y) for x,y in ((-.5,-.5),(width-.5,-.5),(width-.5,height-.5),(-.5,height-.5))]
    edges=[float(corners[i].separation(corners[(i+1)%4]).deg) for i in range(4)]
    # Broad S50 crop/mosaic plausibility bounds; no assumed rendering scale.
    if not all(.05<=side<=10 for side in edges):raise ValueError('JPEG solved field outside supported S50 crop/mosaic bounds')
    cx,cy=(width-1)/2,(height-1)/2
    right,up=world(cx+1,cy),world(cx,cy-1)
    scales=[float(centre.separation(p).arcsec) for p in (right,up)]
    points=[[float(p.ra.deg),float(p.dec.deg)] for p in corners]
    if not np.isfinite(points).all() or not all(s>0 and math.isfinite(s) for s in scales):raise ValueError('invalid derived footprint')
    if sha(jpeg)!=expected_sha256:raise ValueError('public JPEG changed during derivation')
    return {'schema':1,'method':'ASTAP-public-JPEG','fresh':True,'frame':'ICRS','units':'deg',
        'image_sha256':expected_sha256,'width_px':width,'height_px':height,
        'centre_deg':[float(centre.ra.deg),float(centre.dec.deg)],'corners_deg':points,
        'arcsec_per_pixel':scales,'position_angle_deg':float(centre.position_angle(up).deg),
        'parity':int(np.sign(np.linalg.det(w.pixel_scale_matrix)))*(-1 if mapping['flip_x'] else 1)*(-1 if mapping['flip_y'] else 1),
        'centre_separation_arcsec':separation,'pixel_mapping':mapping,
        'solution_sha256':sha(wcs_path)}


def confirmed_footprint(record, target, image_sha256, dimensions):
    """Allowlist geometry only; invalid evidence stays a catalogue marker."""
    from nas_server.public_images import confirmed_image_position
    if confirmed_image_position(record, target, image_sha256) is None:
        return None
    geometry = record.get('final_wcs', {}).get('footprint')
    if not isinstance(geometry, dict):
        return None
    if (geometry.get('schema') != 1 or geometry.get('method') != 'ASTAP-public-JPEG'
            or geometry.get('fresh') is not True or geometry.get('frame') != 'ICRS'
            or geometry.get('units') != 'deg' or geometry.get('image_sha256') != image_sha256
            or type(geometry.get('parity')) is not int or geometry.get('parity') not in (-1, 1)
            or tuple(geometry.get(k) for k in ('width_px', 'height_px')) != tuple(dimensions)):
        return None
    def point(value):
        return (isinstance(value, list) and len(value) == 2
                and all(type(v) in (int, float) and math.isfinite(v) for v in value)
                and 0 <= value[0] < 360 and -90 <= value[1] <= 90)
    centre, corners = geometry.get('centre_deg'), geometry.get('corners_deg')
    scales, pa = geometry.get('arcsec_per_pixel'), geometry.get('position_angle_deg')
    if (not point(centre) or not isinstance(corners, list) or len(corners) != 4
            or not all(point(p) for p in corners) or not isinstance(scales, list) or len(scales) != 2
            or not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in scales)
            or type(pa) not in (int, float) or not math.isfinite(pa) or not 0 <= pa < 360):
        return None
    def vector(p):
        r, d = map(math.radians, p)
        return np.array([math.cos(d)*math.cos(r), math.cos(d)*math.sin(r), math.sin(d)])
    c = vector(centre)
    r, d = map(math.radians, centre)
    right, up = np.array([-math.sin(r), math.cos(r), 0]), np.array([-math.sin(d)*math.cos(r), -math.sin(d)*math.sin(r), math.cos(d)])
    projected = []
    for corner in corners:
        v = vector(corner); z = float(v @ c)
        if z <= .98: return None
        projected.append(np.array([v @ right, v @ up])/z)
    p = np.array(projected)
    # A TAN rectangle has opposite equal edges and its centre at the origin.
    extent = max(float(np.linalg.norm(v)) for v in p)
    if extent <= 0 or np.linalg.norm(p.mean(axis=0)) > extent*1e-3: return None
    if not np.allclose(p[0]+p[2], p[1]+p[3], rtol=0, atol=extent*1e-3): return None
    a, b = p[1]-p[0], p[3]-p[0]
    if abs(float(a @ b)) > np.linalg.norm(a)*np.linalg.norm(b)*.02: return None
    determinant = float(a[0]*b[1]-a[1]*b[0])
    if determinant == 0 or int(np.sign(determinant)) != geometry['parity']: return None
    for length, scale, pixels in zip((np.linalg.norm(a), np.linalg.norm(b)), scales, dimensions):
        if not .05 <= math.degrees(math.atan(length)) <= 10: return None
        if not math.isclose(float(length)*180/math.pi*3600/pixels, scale, rel_tol=.02): return None
    angle = math.degrees(math.atan2(-b[0], -b[1])) % 360
    if abs((angle-pa+180)%360-180) > .1: return None
    previous = record['final_wcs']
    if math.degrees(math.acos(float(np.clip(c @ vector([previous['ra'], previous['dec']]), -1, 1))))*3600 > 120:
        return None
    keys = ('centre_deg', 'corners_deg', 'arcsec_per_pixel', 'position_angle_deg', 'parity', 'width_px', 'height_px')
    return {key: geometry[key] for key in keys}
