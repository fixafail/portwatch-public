## Task: Stage A triage of switches

Each item shows the place where a port reads one of its own switches (an environment variable or
option name), marked `>>`, with the code and comments around it. The names of all projects are
replaced by `PORT`. Select the switches whose code should be checked in detail.

Select a switch if, WITHOUT the player setting anything, the code it controls may
- leave out, delay or simplify draws, passes, shaders, effects, sound or checks of the game,
- compute shaders with other math, precision, loop limits or formats than the console,
- lower, cap, force or replace a resolution, quality, sharpening, frame generation or console setting,
- return placeholder results, patch the game, or hide an error for one shader, address or GPU vendor.
Also select it if the shown code does not tell what the switch changes or what its default is and the
name or a comment suggests one of these effects.

Do NOT select
- switches that clearly do nothing unless someone sets them,
- logs, dumps, captures, statistics, debugging, tests and developer tools,
- paths, window, input, network, account and launcher options,
- caches, threads, memory budgets and optimizations that the comments or code describe as giving the
  same result, unless the shown code itself contradicts that.

Comments are hints, not proof. Answer with the IDs of the selected switches.
