# Assembly: plan and ownership

Bogdan, 2026-11-24 15:42 UTC: "i need an assembly menu. meaning after part
making. In asembly you can slot parts(circuits) together wire them up. And
actually see and control them under different conditions excetera. For example
a ball joint can lock together and a servo actually functions."

This is the plan, not the contract. Builders turn their part of it into change
requests against CONTRACT.md (the manager accepts them, as for CR-circuits-1).
Names and shapes below are a starting point that the CRs may change.

## What the user gets

A third workspace, **Assembly**, next to Model and Electronics.

1. Bring in parts of the project and boards from Electronics.
2. Join two parts by clicking a face on each. The joint type is inferred where
   possible and can be changed: fixed, hinge (revolute), slider (prismatic),
   ball (spherical), cylindrical, planar. Limits are optional.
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
| Multibody simulation: assembly → MuJoCo model, kinematic drag solve, real-time stepping, actuator models, conditions, motion checks, recorded runs | **anvil-motion**, a new project and builder | a different solver, different failure modes and different expertise from FEM; real-time stepping and co-simulation do not belong in the batch FEM engine |
| PWM and GPIO pins out of the emulated MCU, sensor values into it, on a shared clock | anvil-circuits (anvil-circuits-13) | it owns the emulator |
| Assembly workspace UI: placing, face-pick joining, drag, Play/Pause/scrub, condition controls, live plots | app (anvil-19) | |
| Ask can build and explain assemblies | agent (anvil-ba) | after M2 |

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
