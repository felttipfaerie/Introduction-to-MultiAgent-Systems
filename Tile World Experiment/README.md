# Unit 1 — Tileworld

## Run

Open `Tileworld.html` in a modern browser. Everything is contained in that one file, including the simulation engine and interface.

## Controls

- **Start / Pause / Stop:** control automatic playback. Start continues from the current state after pausing or stopping.
- **Back 1 step / Forward 1 step:** move through the last 250 simulation steps. Forward replays an undone step exactly, including environmental changes, or advances a new step if there is no saved future.
- **New step:** advance a new simulation step, replacing any saved future timeline. Starting playback or making a manual move also replaces that future when the next step executes.
- **Reset:** restore the starting world with its applied parameters and seed.
- **Undo:** restore the previous full simulation step, including random state and environmental changes (up to 250 steps).
- **Auto agents / Manual control:** switch between independent agents and manual movement. In manual mode, select an agent and use arrow keys, WASD, or the direction buttons. Other agents wait while the environment advances.
- **Speed:** defaults to two steps per second, with settings from one step every ten seconds to twenty steps per second.
- **Apply & reset world:** apply edited parameters and start a new world.

## Rules

Each agent has a distinct colour and a matching dotted trail showing where it has already travelled. Trails are recorded in Auto and Manual modes, persist after completion, and follow Back/Forward navigation. Reset clears them. Repeated traversal of the same segment is drawn once. Agent numbers and a colour legend identify the agents.

Agents move horizontally or vertically by one cell per step. They can push one tile at a time. One tile fills one hole, which becomes green with a checkmark and is safe to cross. Open holes are dangerous: entering one causes a critical failure and halts the simulation. Undo or Reset can recover from a failure. Automatic agents avoid open holes, including holes that appear in their planned route.

Obstacles and other agents block movement. Filled-cell markers remain until a newly spawned object replaces them. Agents stop when no holes remain by default; disable that option for continuous experiments. Runs also stop at the configured step limit.

## Parameters and experiments

Tune grid dimensions, agent count, initial tiles, holes, obstacle cells, seed, run length, spawning intervals, object lifetimes, and how often agents reconsider their plans. Spawning interval zero disables spawning. Tile or obstacle lifetime zero means permanent.

Hard-bound holes retain full value until expiry. Soft-bound holes lose value linearly until expiry. Each step expires objects, spawns objects, then moves agents.

Utility is the number of filled holes divided by the number of holes that appeared, including initial holes. Value score is tracked separately. Batch experiments run consecutive seeds and report mean utility. Run results can be exported as JSON.

## Simplifications

Agents observe the entire grid and plan independently, with rotating sequential movement priority. The planner considers the six closest tiles and at most 4,000 search expansions per tile. It favors expected hole value per movement step. It is not an optimal solver and cannot plan coordinated moves involving several tiles. Agents explore if they find no plan. Unsolvable worlds can reach the step limit without completion.

This is a simplified educational implementation based on the supplied Tileworld description, not a reproduction of the original research software.

## Inspiration and reference

Inspired by the Tileworld thought experiment discussed in Chapter 2 of *An Introduction to MultiAgent Systems* (Wooldridge, 2009).

Wooldridge, M. (2009) *An Introduction to MultiAgent Systems*. 2nd edn. Chichester, UK: John Wiley & Sons.
