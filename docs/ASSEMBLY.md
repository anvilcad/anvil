# Assembly: plan and ownership

Bogdan, 2026-11-24 15:42 UTC: "i need an assembly menu. meaning after part
making. In asembly you can slot parts(circuits) together wire them up. And
actually see and control them under different conditions excetera. For example
a ball joint can lock together and a servo actually functions."

This is the plan, not the contract. Builders turn their part of it into change
requests against CONTRACT.md (the manager accepts them, as for CR-circuits-1).
Names and shapes below are a starting point that the CRs may change.

## The rule: generic, exactly like the FEM engine

Bogdan, 15:45 UTC: "yes but in the simulator. A servo driven. Or a motor
launching something. Or an elastic band trebushe for all i care. Or even a
chemical reaction producing gas which does something. Thats the point same
thing as anvil FEM".

So anvil-motion gets **no built-in actuator or force catalogue**: no servo
class, no motor class, no spring class. The only built-in parts are the
rigid-body and contact integrator (MuJoCo) and the joints. Everything that
pushes, pulls or turns is a **motion study** written in the same study
language as FEM studies: equations with units, symbols resolved from parameters,
materials and Cantera, and checks. Claude writes it, as it writes FEM studies today.

- A servo is a pin symbol (`pin("D9").pulse_us` from the circuits emulator),
  an equation for the target angle, and a torque law with stall and speed limits
  taken from a cited datasheet record.
- A motor launching something is a motor-curve torque equation on a hinge,
  plus contact with the projectile.
- An elastic-band trebuchet is a force between two anchor points:
  `F = k * max(0, L - L0)` along the band, with k from the band's material.
- Gas from a reaction is Cantera kinetics as ODE state (moles, T) in a closed
  volume, with `p * A` acting on a piston that is a slider joint.
- Checks are the same as for FEM: energy balance (work done by forces against
  the kinetic + potential change), units, and step convergence (re-run at half
  the time step and compare).

The force equations are state ODEs that are evaluated every step and applied
through MuJoCo (qfrc_applied, xfrc_applied, or tendons for bands). Joint and
body quantities are symbols: `angle(hinge1)`, `omega(hinge1)`, `pos(ball)`,
`vel(ball)`, `length(a, b)`.

**The study language becomes a shared library.** It is expr.py, units.py,
chem.py, materials.py, mechanisms.py and the symbol resolution and the
algebraic/ODE planner in study.py; none of these import OCP, gmsh or skfem.
lower.py stays in the engine: weak forms are FEM semantics, not language
(anvil-f8's proposal, accepted 2026-11-24). The package is anvil-lang, in its own private repo,
with a symbol-provider hook (the engine registers geometry and field
reductions, motion registers joints, bodies and pins) and a compiled System
exposing evaluate/rhs, so each consumer owns its clock. Motion is its second real
use, so it gets split out of the engine as a package that both engine and
motion depend on. The engine owner (anvil-f8) does the split, and motion
consumes it. Until then, motion may import anvil_engine directly from a path
dependency, to start without waiting.

The servo, motor and constants material in "Borrowed from rev-vscode" below
remains good input for the **datasheet records and example studies**, not for
built-in models.

## Joints come from geometry, not from a joint tool

Bogdan, 15:49 UTC: "you dont have to have a joint code. The person selects a
part which encapsulates another part and boom a joint. Then friction aplies
like normal. And they they greese it excetera. thats it. No need for fancy
naming."

So the user never picks, names or types a joint. They put a part into or
around another (a ball into a socket, a pin into a hole, a slider into a
channel), and the motion follows from the shapes in contact. Friction comes
from the two surfaces' materials. Greasing is a surface condition on faces
(dry, greased, oiled) that changes the friction law, and it is a cited record
like a material property. The friction law itself is a study, so Coulomb,
viscous or Stribeck are all expressible.

How it is simulated is a measured choice, not a belief. There are two
candidates, run head to head on identical cases:

- **A. Pure contact.** Both parts collide as real shapes (MuJoCo SDF or
  convex-decomposed meshes), so a joint is whatever the contact allows. This is
  fully general, and backlash and wobble from clearance come out on their own.
  The risks are speed (SDF contact is much slower than a joint constraint),
  jitter, and exact-fit CAD parts (zero clearance) that start interpenetrating.
- **B. Recognised from geometry.** When the mating faces form a known pair
  (sphere in spherical cavity, cylinder in coaxial hole, prism in channel), the
  engine recognises it and motion uses the matching constraint, with friction
  applied at the real contact surfaces. Anything unrecognised falls back to A.
  The user sees no difference: still no joint tool, no names.

**Speed is a requirement**, in Bogdan's words (15:51 UTC): "whatever you think
is best just it needs to stay fast." The choice between A and B is ours. These
bars, measured on archserver (Ryzen 5 5600), decide it:

| What | Bar |
|---|---|
| Play, on an assembly of up to 20 parts with firmware co-simulation | at least 1x real time (the default view never runs slow-motion) |
| `place.preview` while dragging a part | at most 30 ms per call (30 Hz drag) |
| Play pressed to the first motion on screen (model build included) | at most 1 s; cache the built model between runs |
| Change a slider (load, grease, voltage) to the new run starting | at most 1 s |

A candidate that misses a bar loses that case even if it is more accurate.
If both miss, report it; do not quietly lower the bar.

Cases: a ball in a socket, a pin in a hole (exact fit, and with 0.1 mm
clearance), a slider in a channel, and the pendulum and four-bar from M2.
Measure the accuracy against the analytic answers, the real-time factor, and
the jitter (RMS of the off-axis motion). Then promote the winner per case and
write the numbers here.

**Measured 2026-11-24 (anvil-motion ba09a1e, docs/AB.md; manager re-ran pin,
pin_mu and fourbar for B and got the same numbers): B wins every case.**

| Case | A1 SDF | A2 CoACD | B recognised |
|---|---|---|---|
| Pin in hole, 0.1 mm: period error | +0.77 % | -0.67 % | +0.008 % |
| Pin in hole, exact fit | +0.40 % | -50.5 % (hulls bind) | +0.008 % |
| Pin, mu 0.3: decay per cycle | +49 % | no clean decay | -0.09 % |
| Ball in socket | -0.90 % | -30.7 % | +0.005 % |
| Slider, mu 0.2: acceleration | -2.2 % | jammed | ~0 % |
| Four-bar: worst angle error | 20.7 deg | 56 deg | 0.024 deg |
| 20 parts: real-time factor (bar 1x) | 0.10x | 0.35x | 101x |

Promoted: B for recognised pairs (pin or shaft in a bore, ball in a socket,
prism in a channel). A2 with cached CoACD is the fallback for unrecognised contact
(impacts, resting, end stops). A1 SDF is opt-in only. What B loses: backlash
and wobble from clearance (reported as a fact on the seat, with A1 as an
opt-in), press-fit binding (recognition flags interference fits), and rolling
in a loose bore. Loops of slider joints are not supported yet.

## What the user gets

A third workspace, **Assembly**, next to Model and Electronics.

1. Bring in parts of the project and boards from Electronics.
2. Put one part into or around another (see "Joints come from geometry");
   the motion follows from the shapes, friction from the surfaces and their
   grease or oil. Nothing is named or picked.
3. Drag a part: it moves only the way its joints allow (kinematics, no physics).
4. Play: rigid-body dynamics with gravity, joint limits, friction and contacts.
5. Actuators: a hobby servo or DC motor on a joint, driven by the firmware that
   runs in the anvil-circuits emulator (`servo.write(90)` turns the arm), and
   sensors (potentiometer, encoder, limit switch) that feed back into the
   firmware.
6. Conditions: sliders and fields for load, supply voltage, gravity direction
   and friction, plus sweeps. Checks name what went wrong, in numbers, e.g.
   "servo stalled: needs 0.31 N·m, rated 0.18 N·m".

## Who owns what

| Piece | Owner | Why there |
|---|---|---|
| Assembly data in the project: instances (part + pose), joints (two face refs + type + limits), actuators (joint + model + link to a circuits pin), conditions | engine (anvil-f8) | it is project data; the engine owns the project document, history and undo |
| Mass properties per part (mass, centre of mass, inertia tensor) from geometry and material density | engine | geometry and materials live there |
| Joint frames from picked faces (axis of a cylinder, normal of a plane, centre of a sphere) | engine | needs OCC topology |
| Multibody simulation: assembly → MuJoCo model, kinematic drag solve, real-time stepping, applying the motion study's forces each step, motion checks, recorded runs | **anvil-motion**, a new project and builder | a different solver, different failure modes and different expertise from FEM; real-time stepping and co-simulation do not belong in the batch FEM engine |
| PWM and GPIO pins out of the emulated MCU, sensor values into it, on a shared clock | anvil-circuits (anvil-circuits-13) | it owns the emulator |
| Assembly workspace UI: placing, face-pick joining, drag, Play/Pause/scrub, condition controls, live plots | app (anvil-19) | |
| Ask writes motion studies (forces, actuators, reactions) like it writes FEM studies, and explains runs | agent (anvil-ba) | the authoring loop already exists for FEM |
| The study language as a shared package (expressions, units, symbols, Cantera) | engine (anvil-f8) | motion is its second real use |

anvil-motion is a peer service, like anvil-circuits: its own repo
(BogdanStamenovic/anvil-motion, private), its own ownbox manifest, a JSON-RPC
WebSocket server on 127.0.0.1:7881, offered during anvil's install the same way
electronics is (install/electronics.sh is the worked example).

## Milestones

| | Deliverable | Done when |
|---|---|---|
| M1 | Assembly data in the project; joints from face picks; drag within joint freedom | A ball joint and a hinge made by clicking faces, dragged live in the app, saved and reopened |
| M2 | Play: gravity, contacts, limits, friction | A pendulum's period matches T = 2π√(L/g) within 1 %; a four-bar linkage tracks its analytic angle within 0.5° |
| M3 | Servo driven by firmware in the circuits emulator | The circuits blinky-class sketch sweeping a servo moves the arm in the app; a stalled servo is flagged with numbers |
| M4 | Conditions, sweeps, motion checks; Ask builds assemblies | "Can this arm lift 200 g at full reach on 5 V?" answered with a check, not a guess |

## Open design points for the CRs

- Time base for co-simulation. The MCU emulator is cycle-driven and MuJoCo is
  fixed-step. Proposal: motion owns the clock, steps at 1 ms, and exchanges pin
  state with circuits each step. Write down the measured real-time factor.
- Collision geometry: convex decomposition of part meshes (e.g. CoACD) versus
  primitives. Measure the cost on the torch and the rocket parts.
- Servo model: PWM pulse width → target angle; a PD loop with stall torque, no-load
  speed and deadband taken from a datasheet record (materials-DB-style, cited).
- Units: SI metres and kilograms throughout, as in the rest of the contract.

## Borrowed from rev-vscode

Bogdan's own rev-vscode (BogdanStamenovic/rev-vscode, public) has an FTC
simulator that is the reference for how this should feel. Read its
docs/ARCHITECTURE.md "The simulator" and contracts 5 and 6, plus
python/pyftc/sim/constants.json and the Java under python/pyftc/sim/java/runtime/org/pyftc/sim/hw.

What carries over:

- **Real code against simulated hardware at the hardware boundary.** rev-vscode
  runs the exact Java it deploys on top of simulated Lynx controllers. Here the
  firmware runs in the anvil-circuits emulator and the boundary is the MCU's pins.
- **Every physical constant is a cited record with `verified: true|false`.**
  Placeholders are labelled, and the simulator lists what it does not simulate
  (`notSimulated[]`). Actuator records (servo, DC motor, gearbox) follow that shape.
- **Actuator models are written from published specs.** A DC motor goes through
  its free-speed and stall points, with friction, gear ratio and load inertia
  (MotorSpec, MotorChannel). For a servo, the pulse width maps to an angle over
  its range, with a slew limit in s/60° (ServoChannel). anvil-motion adds what
  rev-vscode cannot have: a real load from the assembly, so a servo can stall and
  a motor can bog down.
- **The control surface.** There is a Driver-Hub-like run panel, gamepad and
  keyboard input, and a live code trace of the lines that ran and the variable
  values. A timeline records every output change with the source line that
  caused it, and pausing in the debugger freezes simulated time.

What it lacks, which is exactly this work: rev-vscode's README says "the
simulator is a bench of free shafts", with no mechanism, no whole robot and no
contacts. anvil-motion's actuator-in, pose-out protocol could later be the
physics behind rev-vscode's "simulating a whole robot" gap. That would be its
second real use and the point to generalize; until then, build only for anvil.
