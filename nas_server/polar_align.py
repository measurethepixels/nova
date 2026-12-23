"""Offline polar-axis fitting and provisional manual wedge guidance.

Vectors are right-handed east/north/up (ENU). Inputs are FK5 J2000 plate
centres at mid-exposure UTC. No network, settings or telescope access here.
Positive errors mean axis too high / east of the true pole; corrections have
opposite signs. Azimuth is a coordinate angle, also reported projected on sky.
"""
from __future__ import annotations

from contextlib import contextmanager

import numpy as np

ARCMIN = np.pi / 10800
SIDEREAL_RATE = 2 * np.pi / 86164.0905


def unit(v):
    v = np.asarray(v, dtype=float)
    if not np.all(np.isfinite(v)) or np.any(np.linalg.norm(v, axis=-1) < 1e-12):
        raise ValueError("Invalid direction vector")
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def rotate(v, axis, angle):
    """Right-handed Rodrigues rotation, angle in radians."""
    axis = unit(axis)
    v = np.asarray(v, dtype=float)
    return v*np.cos(angle) + np.cross(axis, v)*np.sin(angle) + axis*np.dot(v, axis)*(1-np.cos(angle))


def angles(v):
    e, n, u = unit(v)
    return np.arcsin(np.clip(u, -1, 1)), np.arctan2(e, n)


def error(axis, pole):
    alt, az = angles(axis)
    pa, pz = angles(pole)
    daz = np.arctan2(np.sin(az-pz), np.cos(az-pz)) / ARCMIN
    dalt = (alt-pa) / ARCMIN
    return dict(alt_error_arcmin=float(dalt), az_error_arcmin=float(daz),
                az_sky_error_arcmin=float(daz*np.cos(pa)),
                move_alt_arcmin=float(-dalt), move_az_arcmin=float(-daz),
                alt_direction="lower" if dalt > 0 else "raise",
                az_direction="west" if daz > 0 else "east")


def _normal(b, pole):
    _, s, vh = np.linalg.svd(b-b.mean(axis=0), full_matrices=False)
    if s[1] < 1e-6:
        raise ValueError("Degenerate small-circle geometry")
    n = vh[-1]
    return n if n@pole > 0 else -n


def fit_axis(vectors, pole, *, solve_noise_arcsec=3.0):
    """Fit a small circle, with 200 seeded tangent-noise covariance draws.

    uncertainty_arcmin is the largest tangent-plane 1-sigma axis uncertainty.
    Residual is angular distance from the fitted circle, not algebraic plane
    distance. PE only changes the phase on that circle, so is not fitted as PA.
    """
    b, pole = unit(vectors), unit(pole)
    if b.ndim != 2 or b.shape[1] != 3 or len(b) < 4:
        raise ValueError("At least four solved directions required")
    if not 0 < solve_noise_arcsec <= 30:
        raise ValueError("Invalid solve noise")
    n = _normal(b, pole)
    radius = np.sqrt(max(0, 1-float(np.mean(b@n))**2))
    if radius < np.cos(np.deg2rad(75)):
        raise ValueError("Boresight too close to pole")
    tangents = unit(b-np.outer(b@n, n))
    spread = float(np.rad2deg(np.max(np.arccos(np.clip(tangents@tangents.T, -1, 1)))))
    if spread < 45:
        raise ValueError("RA angular spread below 45 degrees")
    distances = np.arcsin(np.clip(b@n, -1, 1))
    residual = float(np.sqrt(np.mean((distances-distances.mean())**2))/ARCMIN)
    if residual*60 > 3*solve_noise_arcsec:
        raise ValueError("Plane-fit residual exceeds 3 sigma")
    rng = np.random.default_rng(1301)
    noise = solve_noise_arcsec/60*ARCMIN
    draws = []
    for _ in range(200):
        jitter = rng.normal(0, noise, b.shape)
        jitter -= np.sum(jitter*b, axis=1)[:, None]*b
        draws.append(_normal(unit(b+jitter), pole))
    covariance = np.cov(np.array(draws).T)
    uncertainty = float(np.sqrt(max(np.linalg.eigvalsh(covariance)))/ARCMIN)
    if uncertainty > 0.5:
        raise ValueError(f"Axis uncertainty {uncertainty:.3f} arcmin exceeds 0.5")
    return dict(axis_enu=n.tolist(), pole_enu=pole.tolist(), residual_arcmin=residual,
                uncertainty_arcmin=uncertainty, confidence="1-sigma tangent covariance; 3 arcsec solve model",
                spread_deg=spread, final=True, **error(n, pole))


def site_location(settings):
    from astropy.coordinates import EarthLocation
    import astropy.units as u
    lat, lon = float(settings['observer_lat']), float(settings['observer_lon'])
    height = float(settings['observer_elevation_m'])
    if not all(np.isfinite([lat, lon, height])) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Invalid observer site")
    if abs(lat) < 1 or abs(lat) > 80:
        raise ValueError("Site too close to equator/pole for this north-pole implementation")
    if lat < 0:
        raise ValueError("Southern-hemisphere guidance is not validated")
    return EarthLocation(lat=lat*u.deg, lon=lon*u.deg, height=height*u.m)


def _enu(coord):
    alt, az = coord.alt.rad, coord.az.rad
    return [float(np.cos(alt)*np.sin(az)), float(np.cos(alt)*np.cos(az)), float(np.sin(alt))]


def atmosphere(settings):
    """Estimated standard atmosphere, not measured weather."""
    height = float(settings['observer_elevation_m'])
    if not -500 <= height <= 10000:
        raise ValueError("Elevation outside standard-atmosphere range")
    return dict(pressure_hpa=1013.25*(1-2.25577e-5*height)**5.25588,
                temperature_c=10., relative_humidity=.5, wavelength_um=.55,
                source="standard atmosphere estimated from site elevation")


def altaz_frame(mid_utc, settings, *, refracted=True):
    from astropy.coordinates import AltAz
    from astropy.time import Time
    import astropy.units as u
    a = atmosphere(settings)
    return AltAz(obstime=Time(mid_utc, scale='utc'), location=site_location(settings),
                 pressure=(a['pressure_hpa'] if refracted else 0)*u.hPa,
                 temperature=a['temperature_c']*u.deg_C,
                 relative_humidity=a['relative_humidity'], obswl=a['wavelength_um']*u.um)


@contextmanager
def offline_iers():
    from astropy.utils import iers
    # Permit stale predictive values and warn on dates outside local coverage.
    # No observing-session download; receipt metadata makes degradation visible.
    with iers.conf.set_temp('auto_download', False), \
         iers.conf.set_temp('auto_max_age', None), \
         iers.conf.set_temp('iers_degraded_accuracy', 'warn'):
        yield


def iers_metadata(mid_utc):
    from astropy.utils import iers
    from astropy.time import Time
    import astropy.units as u
    with offline_iers():
        table = iers.earth_orientation_table.get()
        mjd = float(Time(mid_utc, scale='utc').mjd)
        last = float(table['MJD'][-1].to_value(u.day))
        predictive = table.meta.get('predictive_mjd')
        return dict(table=type(table).__name__, last_mjd=last,
                    days_beyond_coverage=max(0., mjd-last),
                    predictive_mjd=None if predictive is None else float(predictive),
                    prediction_age_days=None if predictive is None else mjd-float(predictive),
                    auto_download=False, auto_max_age_days=None,
                    degraded_accuracy='warn')


def solve_enu(solve, settings):
    from astropy.coordinates import SkyCoord, FK5
    from astropy.time import Time
    import astropy.units as u
    # Deterministic offline transforms: do not fetch IERS from an observing job.
    with offline_iers():
        t = Time(solve['mid_utc'], scale='utc')
        sky = SkyCoord(ra=solve['ra_deg']*u.deg, dec=solve['dec_deg']*u.deg,
                       frame=FK5(equinox=Time('J2000')))
        return _enu(sky.transform_to(altaz_frame(t, settings)))


def pole_enu(mid_utc, settings, *, refracted=False):
    from astropy.coordinates import SkyCoord, TETE
    from astropy.time import Time
    import astropy.units as u
    with offline_iers():
        t = Time(mid_utc, scale='utc')
        pole = SkyCoord(ra=0*u.deg, dec=90*u.deg, frame=TETE(obstime=t))
        return _enu(pole.transform_to(altaz_frame(t, settings, refracted=refracted)))


def fit_solves(solves, settings):
    from astropy.time import Time
    times = Time([s['mid_utc'] for s in solves], scale='utc')
    mean_time = Time(float(np.mean(times.jd)), format='jd', scale='utc').isot
    vectors = [solve_enu(s, settings) for s in solves]
    fit = fit_axis(vectors, pole_enu(mean_time, settings))
    refracted_pole = pole_enu(mean_time, settings, refracted=True)
    return dict(fit, vectors_enu=vectors,
                mean_utc=mean_time, atmosphere=atmosphere(settings),
                iers=iers_metadata(mean_time),
                refracted_pole_enu=refracted_pole,
                refracted_pole_error=error(fit['axis_enu'], refracted_pole),
                refraction="refracted boresight; primary error against true pole of date")


def remeasure(axis, pole, reference, solved, elapsed_seconds):
    """One-solve rigid-wedge inversion; provisional, never a final PA result.

    Tracking in Earth-fixed ENU is a NEGATIVE rotation about the north axis.
    Wedge altitude rotates about local east; azimuth about local up. Include
    40 arcsec along-track PE in propagated covariance, independent of solve noise.
    """
    if not 0 <= elapsed_seconds <= 1200:
        raise ValueError("Reference expired; full refit required")
    n, solved = unit(axis), unit(solved)
    expected = rotate(unit(reference), n, -SIDEREAL_RATE*elapsed_seconds)
    alt, az = angles(expected)
    if not 25 <= np.rad2deg(alt) <= 70 or abs(np.cos(az)) < np.sin(np.deg2rad(20)):
        raise ValueError("Reference pose poorly conditioned; full refit required")
    if np.arccos(np.clip(expected@solved, -1, 1)) > np.deg2rad(3):
        raise ValueError("Pointing changed over 3 degrees; full refit required")
    east, up = np.array([1., 0, 0]), np.array([0., 0, 1.])
    jac = np.column_stack((np.cross(east, expected), np.cross(up, expected)))
    if np.linalg.cond(jac) >= 10:
        raise ValueError("Wedge Jacobian ill-conditioned")
    # Gauss-Newton with the exact rigid rotation, bounded to the small-angle domain.
    delta = np.zeros(2)
    for _ in range(8):
        x = rotate(expected, east, delta[0])
        predicted = rotate(x, up, delta[1])
        j = np.column_stack((rotate(np.cross(east, x), up, delta[1]), np.cross(up, predicted)))
        delta += np.linalg.lstsq(j, solved-predicted, rcond=None)[0]
    if np.max(np.abs(delta)) > np.deg2rad(3):
        raise ValueError("Wedge adjustment exceeds small-angle limit")
    new_axis = rotate(rotate(n, east, delta[0]), up, delta[1])
    pe = unit(np.cross(n, expected))
    cov_b = (3/60*ARCMIN)**2*(np.eye(3)-np.outer(expected, expected)) + (40/60*ARCMIN)**2*np.outer(pe, pe)
    inv = np.linalg.pinv(jac)
    cov_delta = inv@cov_b@inv.T
    j_axis = np.column_stack((np.cross(east, n), np.cross(up, n)))
    unc = float(np.sqrt(max(np.linalg.eigvalsh(j_axis@cov_delta@j_axis.T)))/ARCMIN)
    return dict(axis_enu=new_axis.tolist(), final=False, uncertainty_arcmin=unc,
                precision="approximately 1 arcmin guidance; confirm with a full refit",
                **error(new_axis, pole))
