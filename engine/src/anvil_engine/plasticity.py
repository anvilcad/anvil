"""Small-strain J2 (von Mises) plasticity with linear isotropic hardening.

Radial return at quadrature points and the consistent (algorithmic) tangent,
vectorised over arrays of shape (..., 3, 3). Nothing here knows about meshes;
fem.py assembles with it. Notation (Simo & Hughes, Computational Inelasticity,
box 3.2):

    sigma_trial = lam tr(e_el) I + 2 mu e_el,   e_el = eps - eps_p - eps_star
    s = dev(sigma_trial),  q = sqrt(3/2 s:s)
    f = q - (sigma_y + H alpha)
    f > 0:  dgamma = f / (3 mu + H)
            sigma  = sigma_trial - 3 mu dgamma s / q
            eps_p += 3/2 dgamma s / q,   alpha += dgamma

Consistent tangent with n = s/|s|:

    C = K I(x)I + 2 mu theta P_dev - 2 mu thetabar n(x)n
    theta = 1 - 3 mu dgamma / q,  thetabar = 1/(1 + H/(3 mu)) - (1 - theta)
"""

from __future__ import annotations

import numpy as np

EYE = np.eye(3)


def dev(a: np.ndarray) -> np.ndarray:
    return a - np.trace(a, axis1=-2, axis2=-1)[..., None, None] / 3.0 * EYE


def ddot(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.einsum("...ij,...ij->...", a, b)


def return_map(eps, eps_p, alpha, lam, mu, sy, H, eps_star=None):
    """(sigma, eps_p_new, alpha_new, dgamma, n, q_trial) for total strain eps.
    lam, mu, sy, H broadcast against eps[..., 0, 0]."""
    lam, mu, sy, H = (np.asarray(x, dtype=float) for x in (lam, mu, sy, H))
    e_el = eps - eps_p if eps_star is None else eps - eps_p - eps_star
    tr = np.trace(e_el, axis1=-2, axis2=-1)
    sig_tr = (lam * tr)[..., None, None] * EYE + (2 * mu)[..., None, None] * e_el
    s = dev(sig_tr)
    snorm = np.sqrt(np.maximum(ddot(s, s), 0.0))
    q = np.sqrt(1.5) * snorm
    f = q - (sy + H * alpha)
    plastic = f > 1e-12 * np.maximum(sy, 1e-300)
    dgamma = np.where(plastic, f / (3 * mu + H), 0.0)
    safe = np.where(snorm > 0, snorm, 1.0)
    n = s / safe[..., None, None]
    # s/q = n / sqrt(3/2): the return direction in stress and in plastic strain
    sig = sig_tr - (2 * mu * np.sqrt(1.5) * dgamma)[..., None, None] * n
    eps_p_new = eps_p + (np.sqrt(1.5) * dgamma)[..., None, None] * n
    return sig, eps_p_new, alpha + dgamma, dgamma, n, q


def tangent_apply(de, lam, mu, H, dgamma, n, q):
    """C_ep : de for a trial strain direction de (..., 3, 3), without forming the 4th-order tensor."""
    lam, mu, H = (np.asarray(x, dtype=float) for x in (lam, mu, H))
    K = lam + 2.0 * mu / 3.0
    qs = np.where(q > 0, q, 1.0)
    theta = np.where(dgamma > 0, 1.0 - 3.0 * mu * dgamma / qs, 1.0)
    thetabar = np.where(dgamma > 0, 1.0 / (1.0 + H / (3.0 * mu)) - (1.0 - theta), 0.0)
    trde = np.trace(de, axis1=-2, axis2=-1)
    out = (K * trde)[..., None, None] * EYE + (2 * mu * theta)[..., None, None] * dev(de)
    return out - (2 * mu * thetabar * ddot(n, de))[..., None, None] * n


def von_mises(sig: np.ndarray) -> np.ndarray:
    s = dev(sig)
    return np.sqrt(1.5 * np.maximum(ddot(s, s), 0.0))
