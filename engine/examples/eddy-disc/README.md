# eddy-disc: braking torque of a rotating disc under a magnet pole

A thin copper disc (radius 100 mm, 2 mm thick) turns at w under one circular pole (radius a = 15 mm,
centre at c = 60 mm from the axis) with a uniform field B0 = 0.5 T across the disc. The study gives the
braking torque at low speed, the regime of an eddy-current damper.

## How it works

In the disc, J = sig (-grad(phi) + v x B), with v = w x r. Current cannot leave the disc, so div J = 0 and
J.n = 0 on its faces. That makes one scalar equation for the electric potential phi, and phi is what
carries the currents' return paths around the pole:

    0 = div(sig*grad(phi) - sig*vec(w*x*Bz, w*y*Bz, 0)) - kreg*phi,   Bz = B0*step(a^2 - (x-c)^2 - y^2)

The insulated faces are the equation's natural boundary condition, so the study has no boundary conditions.
The torque is T = integral(Bz (x Jx + y Jy)) over the disc.

## Checked against

W. R. Smythe, "On eddy currents in a rotating disk", AIEE Transactions 61 (1942) 681-684, eq. 22, in SI:
T = (pi/2) sig b B0^2 a^2 c^2 w (1 - A^2 a^2 / (A^2 - c^2)^2), with A the disc radius and b its thickness.
The paper is in CGS-emu units. The SI form was converted and unit-checked to N*m.

| mesh_size | tets | T / Smythe (c = 60 mm) | T / Smythe (c = 80 mm, near the rim) |
|---|---|---|---|
| 2.5 mm | 36,683 | 1.053 | |
| 1.5 mm | 101,997 | 1.036 | 1.036 |
| 1.0 mm | 357,164 | 1.025 | 1.029 |

The error is first order in the mesh size, because step() cuts the pole's edge through elements.
Extrapolated to zero mesh size the ratios are about 1.003 and 1.013. Without phi, i.e. with no return
paths (what a 2D slice computes), the torque would be 2.12x Smythe at c = 60 mm and 2.42x at 80 mm.

## Two things this example teaches

- **Sign.** The engine's convention is div(+k grad u) (as in 0 = div(k*grad(T)) + q), so the potential
  equation is written div(sig*grad(phi) - ...). The opposite sign gives a negative operator: a direct
  solve still gets the right answer, but the iterative solver (AMG + CG) fails at the first iteration
  on finer meshes.
- **The constant in phi.** With every face insulated, phi is defined only up to a constant. The small
  -kreg*phi term (1e3 S/m^3, about 1e-7 of the conduction term here) fixes it without changing the
  currents.

## Limitations

- Low speed only. The field of the eddy currents themselves (the reaction field, magnetic Reynolds number
  around 1) is not modelled. Torque is linear in w here, while a real brake peaks and then falls at high
  speed (Smythe's eq. 30).
- B0 is given and uniform over a circular footprint. The real gap field of a magnet must come from its
  datasheet or a magnetostatic solve.
- Near the pole's edge the mesh error is 1-3 % at 1-1.5 mm.
