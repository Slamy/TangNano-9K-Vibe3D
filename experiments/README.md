# Incremental renderer experiment

`incremental-integration.patch` records an experimental integration against the former 18-word descriptor renderer. It predates the host-prepared 24-word protocol and cannot be applied directly to the current renderer. It is not enabled. The prototype uses unused descriptor-bank words for three walker states per triangle and charges initialization, stepping, and memory cycles in both render and validation paths.

The general UART-to-video integration suite passed in simulation before the final area-only arithmetic simplifications. After those changes, a full-detail grass view matched its software reference; a second view at 26 seconds was rejected at 2497 clocks on line 258. That rejection is still above the 1800-clock limit. The earlier 2960-clock number was a conservative software estimate and is not an apples-to-apples measurement of the same implementation.

The latest Gowin synthesis reported 8768 logic resources against 8640 available and could not place the design. Timing and post-route behavior were not verified. The patch also retains simulation-only diagnostic assertions and has not passed the complete phase sweep after the final edits. Do not use it to program hardware without further work.
