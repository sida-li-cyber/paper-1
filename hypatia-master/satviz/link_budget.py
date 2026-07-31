"""
GSL / SUL / SSL link budget (Phase 8 / v4 — orbital realism).

Turns the raw geometry of a radio link (elevation, slant range, rain rate,
relative radial velocity) into a per-link capacity and packet error rate
for the DES engine:

    SNR = SYS_GAIN - FSPL(d) - A_rain(R, el) - A_dop(|v_r|)

  - FSPL       free-space path loss at Ku band (12.5 GHz);
  - A_rain     simplified ITU-R P.618 / P.838-3 specific attenuation
               (gamma = k * R^alpha) integrated over the effective path
               through a 3 km rain cell;
  - A_dop      Doppler tracking-residual surrogate, linear in |v_r|
               (real modems compensate the shift itself; the residual and
               oscillator stress grow with the shift, so a linear proxy is
               used and documented as a simplification).

The SNR then drives two observable effects in packet_sim:

  - capacity   DVB-S2-style MODCOD tiers (spectral efficiency steps over
               a 500 MHz channel, capped at the per-type base capacity);
  - error rate BER ~ 0.5*erfc(sqrt(Eb/N0)) mapped from the SNR with a
               fixed reference, clamped to [0, 0.5].

ISLs are optical laser links and keep their fixed 10 Gbps / zero-error
behaviour; the budget applies only to RF user / feeder links.

All constants are module-level so tests and the validation doc can quote
them; SYS_GAIN_DB is calibrated so a 550 km zenith link in clear sky sits
at ~15 dB SNR (top MODCOD tier), degrading to the lowest tier around a
10-deg elevation link in heavy rain — matching the qualitative behaviour
of a real Ku-band LEO feeder link.
"""

import math

# --- RF system -------------------------------------------------------------

FREQ_GHZ = 12.5               # Ku-band user / feeder downlink
BANDWIDTH_HZ = 500e6          # channel bandwidth for MODCOD scaling
LIGHT_KM_S = 299792.458

# Collapsed system constant: EIRP + receive G/T + implementation margins,
# calibrated as described in the module docstring (FSPL(550 km) = 169.2 dB
# -> SNR = 184.2 - 169.2 = 15.0 dB at zenith, clear sky).
SYS_GAIN_DB = 184.2

# --- Rain (ITU-R P.838-3, 12.5 GHz, horizontal polarisation, mid-lat) ------

RAIN_K = 0.0188
RAIN_ALPHA = 1.217
RAIN_HEIGHT_KM = 3.0          # effective rain-cell height

# --- Doppler ---------------------------------------------------------------

# Surrogate for tracking-residual + oscillator stress (see docstring).
# 0.3 dB per km/s -> <= ~2.3 dB at the extreme 7.5 km/s LEO geometry,
# ~1 dB for a typical mid-latitude pass.
DOP_COEFF_DB_PER_KMS = 0.3

# --- SNR -> performance ----------------------------------------------------

# Eb/N0 reference (dB) of the BER mapping: ber = 0.5*erfc(sqrt(10^((SNR-REF)/10))).
SNR_REF_DB = 8.0

# DVB-S2-style MODCOD tiers: (SNR threshold dB, spectral efficiency b/s/Hz).
MODCOD_TIERS = (
    (-2.0, 0.25),
    (2.0, 0.5),
    (5.0, 1.0),
    (8.0, 1.5),
    (11.0, 2.25),
    (14.0, 3.0),
)

EARTH_R_KM = 6371.0


def fspl_db(dist_km):
    """Free-space path loss (dB) at FREQ_GHZ over dist_km."""
    return (92.45 + 20.0 * math.log10(max(dist_km, 1.0)) +
            20.0 * math.log10(FREQ_GHZ))


def slant_range_km(elev_deg, sat_alt_km):
    """Slant range (km) from a ground observer to a satellite at altitude.

    Spherical-Earth law-of-cosines solution; elevation is clamped to a
    small positive floor to keep the geometry well defined.
    """
    el = math.radians(max(elev_deg, 0.5))
    h = max(sat_alt_km, 1.0)
    r_sin = EARTH_R_KM * math.sin(el)
    return -r_sin + math.sqrt(r_sin ** 2 + h * (2.0 * EARTH_R_KM + h))


def rain_attenuation_db(rain_mmh, elev_deg, dist_km):
    """Simplified ITU-R P.618 rain attenuation (dB).

    Specific attenuation gamma = k * R^alpha (P.838-3) integrated over the
    effective path through the rain cell: the slant distance up to the
    rain height, capped by the total slant range.
    """
    if rain_mmh <= 0.0:
        return 0.0
    gamma = RAIN_K * rain_mmh ** RAIN_ALPHA
    el = math.radians(max(elev_deg, 2.0))
    eff_path = min(dist_km, RAIN_HEIGHT_KM / math.sin(el))
    return gamma * eff_path


def doppler_shift_khz(v_r_kms):
    """Signed Doppler shift (kHz) at FREQ_GHZ for radial velocity v_r
    (km/s, positive = receding)."""
    return FREQ_GHZ * 1e6 * v_r_kms / LIGHT_KM_S


def link_budget(elev_deg, sat_alt_km, rain_mmh=0.0, v_r_kms=0.0,
                base_cap_bps=1e9):
    """Full budget for one RF link -> dict of effects and DES parameters.

    Returns snr_db / fspl_db / rain_db / dop_db / doppler_khz / dist_km
    for telemetry, plus capacity_bps and error_rate for packet_sim.
    """
    dist = slant_range_km(elev_deg, sat_alt_km)
    fspl = fspl_db(dist)
    rain = rain_attenuation_db(rain_mmh, elev_deg, dist)
    dop = DOP_COEFF_DB_PER_KMS * abs(v_r_kms)

    snr = SYS_GAIN_DB - fspl - rain - dop

    eff = MODCOD_TIERS[0][1]
    for threshold, tier_eff in MODCOD_TIERS:
        if snr >= threshold:
            eff = tier_eff
    capacity = min(base_cap_bps, BANDWIDTH_HZ * eff)

    ber = 0.5 * math.erfc(math.sqrt(10.0 ** ((snr - SNR_REF_DB) / 10.0)))
    ber = min(0.5, max(0.0, ber))

    return {
        "snr_db": snr,
        "fspl_db": fspl,
        "rain_db": rain,
        "dop_db": dop,
        "dist_km": dist,
        "doppler_khz": doppler_shift_khz(v_r_kms),
        "capacity_bps": capacity,
        "error_rate": ber,
    }
