# shrink-fit: contact between two parts, no separation (bilateral)

A steel hub (bore 10 mm, outside 20 mm) shrunk into a steel rim (20-30 mm) with 10 um of radial
interference, 5 mm thick, in plane strain (both faces held in z). The study gives the bore's and the rim's
radial displacement and the normal stress on the contact face.

## How it works

The two parts touch at r = 20 mm. One elasticity equation runs over both, and an interface couples the
touching faces with a normal spring that carries the interference:

    "interfaces": [{"between": ["hub.outer", "rim.inner"], "type": "contact",
                    "expr": "kn*(dot(u_other - u, n) - delta)*n"}]

- `kn` is a penalty stiffness, about 100x E/h (here 1e16 Pa/m for steel at h = 2.5 mm). Larger means less
  spurious penetration, until the solver's conditioning suffers.
- `delta` is the radial interference; 0 for parts that only touch. `- delta` is the right sign: `+ delta`
  mirrors the answer (the hub grows instead of shrinking).

## The assumption, and how to check it

This spring pulls as well as pushes: the faces can never separate. That is right while the contact stays in
compression, and wrong where real parts would open. Check it with the normal stress on the contact face,
`sn_max = max(n.sigma.n, hub.outer)`: sn_max <= 0 means compression everywhere and the result holds. Where it
is positive the spring is holding the faces together where real parts would separate, and the result is
too stiff there.

The stress output's equation names `"region": "hub"`, so E and nu resolve from the hub's material.

## Checked against

Lame, plane strain, same material (E 193 GPa, nu 0.29): contact pressure p = 24.69 MPa, bore u_r = -3.125 um,
rim u_r = +5.625 um. The study at 2.5 mm (4,969 tets): bore -3.1157 um (-0.30 %), rim +5.6296 um (+0.08 %),
contact normal stress -25.8 to -23.7 MPa (compression everywhere).

## One-sided contact: studies/shrink-fit-spin.json

The same fit with 2 um interference, spun up. Real parts separate, so the interface uses the one-sided form:

    "expr": "kn*min(dot(u_other - u, n) - delta, 0)*n"

The spring acts only where the faces press. The engine solves this by an active set: every facet starts
closed, and each pass re-solves and re-reads each interface facet's gap until no facet changes state. The
result's `resources.per_equation[].contact` lists the passes. As the speed rises the rim grows more than the
hub, the pressure falls, and near 1,966 rad/s the fit lifts off.

**Support.** Once contact opens, a part held only by that contact moves freely: these rings are held only in
z. The engine refuses that case in words ("after contact opened, part 'hub' is held only in z (free
rigid-body motion); add a support ... or a weak foundation") and never adds a foundation by itself. This
study holds them with a weak foundation `- k0*u`, k0 = 1e10 Pa/m^2, about 5e-6 of E/L^2. Weaker (1e6) was
not enough: tiny numerical forces then moved a free ring by micrometres, and the contact set never settled.

Checked against the exact plane-strain solution (Lame with the centrifugal load, p = 0 once separated):

| speed | bore u_r (FE / exact) | rim u_r (FE / exact) | contact stress |
|---|---|---|---|
| 0 | -0.6231 / -0.625 um | 1.1259 / 1.125 um | -5.16..-4.75 MPa (p = 4.94) |
| 983 rad/s (0.5x lift-off) | -0.3379 / -0.3383 um | 1.3652 / 1.3652 um | -3.91..-3.51 MPa (p = 3.70) |
| 2,948 rad/s (1.5x, separated) | 1.1664 / 1.1738 um | 4.6833 / 4.6929 um | -0.02..+0.13 MPa (p = 0) |

## Limitations

- The bilateral study cannot separate: wherever its sn_max > 0 use the one-sided form (shrink-fit-spin).
- The faces must touch (coincident surfaces, zero clearance): there is no gap between separately meshed
  faces, and no friction.
- Contact with plasticity is not combined yet (an elastic equation only).
- The penalty leaves a small interpenetration, delta_spurious = p/kn (here 2.5 nm).
