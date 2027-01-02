# Atlas from the ground up

**Why is there a sea between these mountains?** A map shows the water. A physical explanation needs a sequence of events. The crust might have stretched and thinned. Cooling could have lowered the sea floor. Sediment could have filled part of the depression, its weight bending the rock underneath. Water could have overtopped a sill and escaped.

Atlas has calculations for pieces of that story. Their inputs decide which questions they can answer. This guide follows a hypothetical coast from an initial map to a saved result. The examples are illustrations. No particular run is assumed to have produced this coast.

[Technical companion](SYSTEMS_REFERENCE.md) · [Evidence and open questions](CURRENT_STATE.md) · [Detailed science chapters](../tectonics/docs/HOW_TECTONICS_IS_MADE.md) · [Read a result](INTERVAL_RESULTS.md)

## Pick the question first

| Your question | Start here | What you can learn |
| --- | --- | --- |
| What did we put into the world? | [Starting conditions](#where-the-world-comes-from) | Which features were prescribed, drawn or calculated |
| Why is the ground moving? | [Forces](#why-plates-move) | The difference between imposing motion and solving for it |
| Where did the rock and heat go? | [Material](#following-the-rock), [heat](#following-the-heat) | How transfers affect neighbouring regions |
| How can a sea open, close or fill? | [Boundaries](#three-futures-for-a-coast), [surface](#from-bedrock-to-water) | Which local processes can change a landscape |
| What keeps a simulation honest? | [Numerics](#when-a-computer-has-to-decide), [results](#what-a-pass-means) | The difference between a balanced calculation and an accurate one |
| Can I stop, share or continue a run? | [Saved work](#what-is-saved) | Which artefact to keep |
| How does it run on a home computer? | [Resources](#how-the-machine-shares-the-work) | What can run together and why work sometimes stays serial |

## Where the world comes from

A **plate** is a moving region. A **cell** is a small volume used for calculation. A **column** is a vertical stack of material. A plate may cover many columns and cut through many cells. A grid line on a map need not be a geological boundary.

Atlas has several ways in. A researcher can supply motion to study its consequences. A generated starting world can draw a pattern of plates and crust from a seed and settings. The starting temperature is an assumption wherever there is no earlier thermal history. An experiment can also start with a physical state and ask what motion the forces support.

**How long does the rock actually move?** Imagine starting a stopwatch nine seconds before the end of an experiment. If the calendar is counting seconds from a very distant starting date, the computer might round the two calendar readings to 16 seconds apart. The [New World calculation](../tectonics/docs/NEW_WORLD_EVOLUTION.md#elapsed-time-and-the-calendar) uses the stopwatch reading. Its saved calendar dates can still round.

Young ocean floor cools most sharply near the surface. Equally thick layers can miss that steep temperature change. Atlas places its 30 starting ocean layers closer together where the temperature changes fastest with depth in that particular column. This affects the strength and weight of the plate. Opening an older save keeps the ocean it already contains.

Imagine drawing a line down the middle of a continent. Naming the two halves creates two labels. A physical split needs a reason for the connection to fail and an account of what happened to the connecting rock. This is why Atlas distinguishes an initial arrangement, an imposed change and a predicted event.

**Look deeper** · [World construction](../tectonics/docs/how-it-works/04-new-worlds.md) · [Initial physical state](../tectonics/docs/I04_CAUSAL_START.md) · [Spherical networks](../tectonics/docs/I03_SPHERICAL_NETWORK.md)

## Why plates move

Consider neighbouring columns, one high and thick, the other low and thin. Their material has different weight and sits at different heights. Gravity can drive spreading. The rock's strength resists deformation. Temperature, composition and earlier damage can change that resistance.

Atlas can represent a plate's motion as rotation about an axis through the planet. The same rotation moves points near that axis much less than points far from it. Along a curved boundary, sections can close, open or slide at different rates. Looking at a single arrow for each plate hides that distinction.

For a detailed region, the model can divide the rock into small volumes and calculate slow flow and pressure together. Think of a very viscous substance pushed through a confined space. Where it can go depends on the surrounding material and the conditions at the edges. A regional solution only describes that experiment. For two-way coupling, its reaction must also influence the enclosing calculation.

**Why solve the same problem in different ways?** A direct method can need a lot of memory. An alternative called multigrid uses coarser views of the region to correct errors that stretch across many cells. In [tests with ten cells along each side](../CHANGELOG.md#010dev820---2026-12-31), multigrid reserved 0.36 GiB against 9.1 GiB for the direct method. Most repeat solves took 0.6 to 4 seconds against 9 to 16. A narrow band of much weaker rock could still defeat both automatic choices. The linked plate experiment keeps the direct method.

In one test, rock on one side of a boundary resisted flow 10,000 times as strongly as rock on the other. Two ways of solving the same equations agreed closely on a coarse grid. Both still missed the known pressure field by about 12% overall. Why? A computer can solve the equations very precisely even when the grid leaves out important detail.

Imagine drawing a pressure graph along the boundary. An experimental option lets the slope on one side differ from the slope on the other. It improved the pressure estimate across the box when the boundary lined up with the grid. In a test where the material changed smoothly, the usual method gave the more accurate pressure. Atlas still uses that method for interval runs.

Now ask how hard the two sides pull on each other. In a test with a known answer of 2 newtons, Atlas estimated 13.69 newtons from the stiff side. The test passed because it judged the error against the much larger stresses across the box. To judge the pull on the boundary, we need to compare it with the 2 newtons directly. [See the measurements](SYSTEMS_REFERENCE.md#the-regional-calculation).

Rock can also become easier to deform as it flows faster. That creates a circular problem. Atlas needs the rock's resistance to calculate the flow, and the flow to calculate the resistance. In some experiments it uses several recent guesses to choose the next one. It still has to solve for the flow again to see whether the two agree.

**Look deeper** · [Gravity](../tectonics/docs/I01_GPE.md) · [Rock strength](../tectonics/docs/I01_STRENGTH.md) · [Flow and deformation](../tectonics/docs/how-it-works/05-experimental-dynamics.md) · [Forces and motion](../tectonics/docs/I01_MOTION_COUPLING.md)

### How closely does a boundary follow a plate?

A plate can turn as one rigid piece, while the calculation represents its edge with a collection of small faces. Atlas records how far the motion on those faces departs from the rigid motion. A useful comparison uses the same faces and the same frame of reference for both measurements. A number quoted for a whole plate in a different frame can give a misleading impression of the error.

## Following the rock

Paint a stripe through a buried rock layer. After a plate moves, the stripe can pass through several grid cells. The rock carries its age, composition and thermal history. A new cell address alone tells you none of these.

A **cohort** groups material with a shared history. A **support** describes where a piece can physically exist. The portion of a cell occupied by a support can change even when the rock itself remains intact. Atlas must distinguish motion, a change of representation and an actual addition or loss of material.

Suppose 12 cubic metres cross a boundary eastwards and 10 cross westwards. The net flow is 2 cubic metres eastwards. If the two streams carry different rocks, moving only 2 cubic metres would give the wrong mixture. Even the mass transferred depends on the density of each stream. This is why some calculations retain both directions.

The same distinction matters inside a magma reservoir. Suppose 100 kg circulates back into the reservoir and 1 kg leaves for a neighbour. The outgoing streams carried 101 kg in total, yet the reservoir lost just 1 kg. Atlas keeps both figures and follows each ingredient by name, even if two records list them in a different order.

Sometimes the direction is clear before Atlas works out the amount. On a rectangular grid wall, the normal speed from rigid rotation varies linearly across the wall. If it points east or is zero at all four corners, it cannot point west anywhere inside. Atlas can skip the westward calculation. It still has to find how much rock actually touches the wall.

A contact can appear halfway through a step and disappear before the end. Atlas has methods that bound what happened between the two views. Where the answer is uncertain, they can divide that part of the time span and try again within the available work limit.

Suppose the hottest part of the stripe slips across a cell boundary early in the step. Looking only halfway through could miss it. An optional method samples the crossing at three times and can take more samples over shorter periods. This helps estimate which part of the rock went through. The separately measured volume still decides how much went through. A very brief crossing can still escape the samples.

**Look deeper** · [Transport and regridding](../tectonics/docs/how-it-works/01-foundations.md#w02-preserve-material-while-changing-its-location-and-representation) · [Moving state](../tectonics/docs/I05_MOVING_STATE.md) · [Directional transfers](SYSTEMS_REFERENCE.md#motion-and-transfer)

Imagine a plate turning one degree every million years around the same axis. After three million years, Atlas can describe that part of its history as one three-degree turn. If the axis or rate changes, it keeps the turns in order. The interval now being calculated stays separate so Atlas can still follow a boundary as it moves.

### What if two routes both balance the books?

Imagine a donor losing a cup of material to two neighbours. Knowing the total loss cannot tell us how much went each way. Sometimes even the best geometric measurements leave several possible answers. Atlas first honours the measured limits. Where a piece might have disappeared altogether, it favours leaving it empty when that fits the other constraints. For remaining ties it shares the uncertainty according to how much room each route has. Two routes with different ranges can receive different amounts.

This makes the choice explainable. The actual path of a particular grain of rock remains uncertain. A separate question is what the moving material carries. The ordinary calculation uses the donor cell's average properties. An experimental option estimates how properties vary across the donor, so material leaving its hot side can differ from material leaving its cold side.

### Why sample a crossing more than once?

Imagine that most of the rock crosses early, while the opening is near the hot end of a cell. By halfway through the step the opening has moved towards the cool end. A snapshot at halfway can give the right amount of rock but assign it too little heat.

An option called **GL3** samples three times in each part of the step, giving more weight to times when more rock crosses. One version can also follow a moving surface between cells on the same plate when rock crosses in one direction. This can matter well inside a plate. What matters is where the rock came from and how much its properties vary there. See [how Atlas chooses a crossing position](SYSTEMS_REFERENCE.md#when-a-cut-moves-during-the-step).

## Following the heat

A cup and a bath can have the same temperature while holding very different amounts of thermal energy. In Atlas, rock carries energy as it moves. Heat can also pass through a shared surface while the rock stays in place. Melting consumes energy and changes the material. Each process needs its own account.

For a simple insulated pair of cells, suppose the left cell gives the right one 6 joules. With heat capacities of 2 and 3 joules per kelvin, the left cools by 3 kelvin and the right warms by 2. Their temperature changes differ. The energy exchanged is identical.

The detailed heat calculation estimates how temperature varies inside irregular cells and along their shared surfaces. Neighbours agree on one energy transfer per internal surface. If rounding makes the stored result physically inadmissible, the solver can adjust several transfers together. A change that helps one cell has consequences for its neighbours. Sometimes the solver must refuse the step.

During the third interval of one run, six tiny cells kept swapping between their lower and upper temperature limits. Adjusting transfers to help one cell could undo the correction for another. If the quick search repeats itself, Atlas can now try a slower search for transfers that work together.

At 1,523 kelvin the gap between consecutive temperatures a computer can store is larger than the old rounding allowance. Atlas now works out how much rounding each cell can experience from its temperature and the transfers across its faces. The whole system's temperature limits and the energy balance still apply.

What if a cell is already at the hottest temperature allowed? Even a tiny rounding error can push it over. As a last resort, Atlas nudges the heat transfers around affected cells towards a simpler estimate. Each change still credits one neighbour with what the other gives up. If the result cannot meet the original limits, the step stops.

An insulated wall lets no heat pass. A wall held at a fixed temperature can supply or absorb heat. A specified power tells the solver how fast energy crosses. These choices affect both the physical experiment and which calculation Atlas uses.

Imagine a temperature estimate that is slightly too warm across a whole region. Fixing one neighbourhood at a time can leave that broad error in place. Atlas can group neighbouring parts of the calculation, estimate a correction across the groups, then apply it back to the individual faces. It can repeat the grouping if the first set of equations is still too large. The original fine-scale equations decide whether the answer is good enough.

**Look deeper** · [Heat and phase changes](../tectonics/docs/I01_PHASE_ENERGY.md) · [Heat through columns](../tectonics/docs/W03_THERMAL_COLUMNS.md) · [Heat solver and rounding](SYSTEMS_REFERENCE.md#heat-from-equations-to-stored-values)

### Why keep a temperature profile at a plate boundary?

Imagine two blocks of rock with the same average temperature. One has a hot skin and a cool centre. The other is warm throughout. If the outermost hundred metres of each block sink into a trench, the first block carries more heat down with it. The average alone lost the detail that mattered.

In one Atlas experiment, heat spreads a characteristic distance of about 280 metres in 3,000 years. A single cell in the regional map can be much wider. An optional calculation keeps a finer temperature profile on each side of the contact. It tracks heat passing between the plates and heat travelling with the rock. While it does so, the main heat calculation closes that route so the same heat cannot cross twice.

The edge of the detailed region matters too. Rock entering through a wall brings heat with it. Heat can also spread through that wall while the rock hardly moves. Atlas now estimates how much heat the calculation may have missed in individual cells, across a trench and in sinking rock. An estimate can flag a problem without telling us the largest possible error.

If a trench speeds up, more rock can sink during the next step. Atlas keeps track of how much heat leaves **during that step** and how much has left **since the contact formed**. When the map of cell faces changes, the heat history needs to follow the same contact.

In a regional experiment, one ridge and one trench stayed active for two steps. Atlas saved the first step, reopened it in a new process and repeated the second. The temperatures, stored heat and error scores matched the uninterrupted calculation. Cancelling before saving the new result left the first step intact.

Every score in that experiment met its limit. The closest came to 0.0993% against a 0.1% allowance. That measures how much room the calculation had for error under its own assumptions. It cannot tell us how closely the temperatures match a real trench. The experiment used the ordinary transport method. A second experiment with the moving-interface GL3 option also met every score limit and reproduced the second step after restart. Plain GL3 still needs that comparison. [See the results and their limits](../tectonics/docs/CONTACT_HEAT.md#what-the-comparisons-establish).

### How deep should an old ocean be?

Ocean floor generally cools and sinks as it moves away from a ridge. Atlas can compare its calculations with a published cooling plate called HWR-2. For ocean floor older than 120 million years, the earlier synthetic example gave depths about 1.3 km too shallow. The reference plate fits the depth observations much better. Those observations helped set its parameters, so predicting depths at independent sites remains a separate test. Generated worlds still use their existing settings. See [ocean-floor calibration](https://github.com/Atlantispy/atlas/issues/128).

## Three futures for a coast

### The sides pull apart

Imagine two ridges opening at the same time. Both receive basalt, but each has a limited supply. If one ridge runs short, it cannot quietly use the other ridge's allocation just because the rock has the same name. Atlas tracks the supply separately for each ridge, side and layer.

Fault movement and stretching can thin the continent. A weak connection can still contain rock. Atlas treats loss of mechanical influence, material separation and the creation of oceanic crust as different events. Each needs its own evidence. In the spreading models, newly formed rock starts hot. Its cooling age begins when it forms. Cooling changes its density and the support it gives the surface.

[Extension](../tectonics/docs/W05_REGIONAL_EXTENSION.md) · [Breakup](../tectonics/docs/I01_BREAKUP_CLOSURE.md) · [Sea-floor spreading](../tectonics/docs/W06_SPREADING.md) · [Ocean cooling](../tectonics/docs/W06_COOLING.md)

### The sides converge

Rock may thicken, be displaced along faults or be carried beneath another plate. A model must say where the displaced material goes. Melt production, separation from the parent rock, transport and eventual arrival are distinct calculations. A location above a descending plate cannot receive unlimited magma.

[Shortening](../tectonics/docs/W08_SHORTENING.md) · [Subduction](../tectonics/docs/W08_SUBDUCTION.md) · [Melting](../tectonics/docs/I01_MELTING.md) · [Delivery](../tectonics/docs/I01_DELIVERY.md)

### The sides slide past each other

A straight sliding boundary may have little closing motion. A bend can concentrate compression on one side and opening on the other. Where three boundaries meet, moving one can change how the others connect. The available experiments distinguish specified changes to a network from events the model can initiate itself.

[Boundary regimes](../tectonics/docs/W08_REGIMES.md) · [Junctions](../tectonics/docs/I01_JUNCTION_EVENTS.md) · [Transitions](../tectonics/docs/I01_TRANSITIONS.md)

## From bedrock to water

The surface reflects several effects. Thick or hot material can support high ground. A load can bend the supporting layer over a broad area. Sediment adds thickness and weight, and can compact as pore space closes. A metre of deposition need not raise the final surface by a metre.

Now pour water into a hollow. How much is available? Where is the lowest way out? Is the hollow connected to the ocean below the water level? A depression can hold a real lake. A drainage calculation that finds a route to a spill point does not supply the water needed to reach it. Erosion moves material into transport, storage or export. The next calculation must start with the resulting stocks if these components are coupled.

[Surface loading](../tectonics/docs/W04_COLUMN_LOADS.md) · [Compaction](../tectonics/docs/W03_COMPACTION.md) · [Drainage and sediment](../tectonics/docs/W09_SURFACE_PROCESSES.md) · [Water](../tectonics/docs/W09_WATER.md)

## What happens in one interval

An interval is a span of simulated time. Root is the starting point. IV1, IV2 and IV3 count advances. They tell you nothing about the length of each step. In the standard small test world a step represents one thousandth of a second. In the [Earth-scale example](SYSTEMS_REFERENCE.md#three-small-world-intervals-and-two-at-earth-scale) it represents 3,000 years. In either case the time on a stopwatch measures how long the computer worked.

| Stage | Question it answers | What can go wrong |
| --- | --- | --- |
| Start or reopen | Which material, motion and history do we have? | A required part of the earlier state is missing. |
| Propose | Which motion and time span are being tried? | Forces, geometry or numerical limits rule out the proposal. |
| Move and exchange | Which pieces touch, and what crosses each boundary? | A small contact cannot be resolved to the required precision. |
| Update | What now occupies each region, and how much heat does it hold? | Transfers disagree with available material or allowed temperatures. |
| Balance and save | Do the mass and heat accounts close? | An unexplained difference stops Atlas sealing the interval. |
| Read the result | Is the save complete, and what did the reader examine? | A missing record can stop the reader. A routine read can leave damage elsewhere undiscovered. |
| Adopt | Which state is allowed to become the next starting point? | An unfinished candidate still exists, but the earlier adopted state remains the reference. |

This is the order of dependencies. Calculations can feed back into one another within a step. The regional demonstration, the assembled component workflow and the long-term goal of evolving a whole planet have different scopes. [Check which combinations have actually run](CURRENT_STATE.md#current-delivery-and-acceptance).

**What does an accepted step tell me?** In the joined regional calculation, Atlas solves for motion, moves the rock and updates the heat. If you continue, it works out the next motion using the changed rock and the new forces. If you stop, the last map shows where the rock ended up. Atlas has yet to solve how it would move from there.

For a saved interval, the [reader's report](INTERVAL_RESULTS.md) tells you whether it used the balance already calculated or independently reconstructed the result. The ordinary reader uses the saved figures when available. Request the [full reader](../tectonics/docs/how-it-works/06-physical-integration.md#request-a-full-fresh-reader-proof) if the experiment calls for an independent calculation.

### Can a moving boundary cross a cell between two snapshots?

Yes. Imagine a strip of rock that enters a grid cell and leaves again before the next snapshot. Both pictures show an empty cell. To skip the calculation, Atlas can show that the moving strip stayed strictly beyond one wall for the entire interval. If it might have touched that wall, this shortcut cannot settle the question.

To estimate how much of a box a curved piece of rock occupies, Atlas can draw a simpler shape that safely contains the rock. If that shape fits in a much smaller box, Atlas cuts away the unused space. If the answer is still too uncertain, it splits the box along its longest side. Think of a thin strip crossing a wide map square. Most of the square can be ruled out before measuring the strip in detail.

### Can two pieces touch without exchanging rock?

Yes. Imagine two flat sheets crossing along a line. They touch, but that line has no area through which material can flow. Sometimes the rules defining a moving boundary squeeze the possible contact onto just such a line. The sheets might even line up for an instant. A single instant contributes no lasting transfer at a finite flow rate.

Atlas can skip the detailed calculation when it proves this for the whole interval. Imagine a fan and a straight edge turning about the same pin. If both arms of the fan stay on the excluded side of the edge, with at most one just touching, none of the space between them can cross it. Atlas applies a [three-dimensional version of this test](SYSTEMS_REFERENCE.md#when-geometry-can-rule-out-a-transfer). If the test cannot settle the question, Atlas continues the calculation.

There is a catch when a plate changes its axis of rotation. A corner on today's axis can have moved yesterday. Using the motion of one corner for the whole edge could make a real overlap look like a touch. Atlas keeps the two corners' separate movements whenever one rotation would misrepresent either of them.

## When a computer has to decide

Suppose a point lies very close to a plate boundary. A tiny numerical error can put it on the wrong side. When fast arithmetic establishes the side unambiguously, that answer can be used. Otherwise a more exact calculation may be needed. An exact tie can have its own physical ownership rule.

Even an exact fraction can become impractical to store after many steps. For a measured range Atlas can move the lower end down a tiny amount and the upper end up. The true value stays inside. When recording a transfer between cells, it uses the same amount on both sides and accounts for the rounding difference.

There are three separate questions. Did the program solve the chosen equations closely enough? Do those equations approximate the intended physics well enough at this resolution? Do the results agree with independent observations or trusted reference problems? A yes to the first leaves the other two open.

[Exact arithmetic](../shared/docs/exact.md) · [Validation](../tectonics/docs/W10_VALIDATION.md) · [Technical interpretation](SYSTEMS_REFERENCE.md#what-the-evidence-measures)

## How the machine shares the work

The main process can look ahead and give a group of upcoming calculations to a worker. While the worker is busy, the main process handles earlier requests. Sending tiny jobs can take longer than doing them locally. Sending too much at once can leave the main process waiting for one slow job or use too much memory. The scheduler uses time and size estimates and responds to the results it sees.

Suppose a worker has ten walls to measure and spends its planned time on the first three. It finishes the wall in progress and hands back the seven untouched walls. Other workers or the main process can take those. A wall appearing twice on a work list therefore need not have been measured twice.

For heat, one process can estimate a safe range of temperatures while another builds the detailed equations. Both need memory at the same time. If they cannot fit together, the main process can do the two jobs in turn. The [heat timing example](SYSTEMS_REFERENCE.md#heat-solver-memory-and-time) explains why overlapping six seconds of work can save considerably less than six seconds.

The heat solver can work through a large table on disk a section at a time. In one regional comparison, forcing this choice more than doubled preparation and solve time. Atlas can also store the directions it has already tried on disk and read them back in strips as it refines the answer. [The regional comparison](SYSTEMS_REFERENCE.md#heat-solver-memory-and-time) predates that second option. How much memory and time a whole planet would need remains open.

A memory reservation is space the program sets aside in its budget. The operating system measures memory differently. Idle workers, result buffers and the main calculation can all need space at once. This helps explain why eight processor cores need not mean eight workers.

For a managed run, Atlas leaves 1 GiB free for the machine. A job expected to need 6 GiB therefore needs at least 7 GiB free to start. It can still have to wait for other jobs. If free memory falls below the reserve during the run, Atlas stops the run.

The number of rock layers matters too. A column can now carry more than 32 layers when there is room. Atlas moved and restored columns with 33 layers in a focused test. Other calculations have their own limits. The [layer tests](SYSTEMS_REFERENCE.md#layers-and-starting-volumes) show why adding detail to a column and running a whole interval with that detail are separate achievements.

[Execution and resources](SYSTEMS_REFERENCE.md#execution-and-resources) · [Machine limits](../shared/docs/machine.md)

### How does moving rock become a heat map?

Imagine a layer of rock cutting across a stack of square tiles. A tile may hold part of the layer, or several pieces that belong to different bodies of rock. Atlas needs the volume of each piece and the area it shares with its neighbours. Heat can pass through a shared face. A cut drawn purely to divide the work should disappear when its two sides belong to the same heat cell.

Atlas first finds points inside the rock to guide the grid. Once the grid is settled, workers can cut different parts of the layer at the same time. They can skip a block of tiles entirely above or below it. When a cut is needed, one slice gives both halves. The workers can measure the pieces while they still have the shapes in hand. The main process takes the pieces in order and matches the faces.

**Can Atlas measure a piece of rock yet still struggle to calculate its temperature?** Yes. Imagine standing inside a curved corridor. You know how much space it holds, but you cannot see around the bend. The heat method needs a point from which straight lines can reach every face of a cell without leaving it. In a separate Earth-sized test with a thin upper layer, Atlas measured all 2,380 pieces. One curved piece failed that visibility requirement, so the test stopped before heat could flow.

In [one replay of the second interval](SYSTEMS_REFERENCE.md#building-the-thermal-mesh), six workers helped bring assembly and joining down from about 70 seconds to 54. The processors together did about as much work as before. The workers sent larger replies because they included measurements the main process used to calculate.

### Why might a worker be idle when work is waiting?

Suppose the first measurement is slow and the next ten finish quickly. Atlas must use the answers in order. It can keep the ten answers without reserving space for ten extra copies of the programs that produced them. During initial measurements it hands a worker's memory booking on to its next batch. The waiting answers still need space, but that worker can get on with the next measurement.

On a first run, Atlas may also have to translate parts of the calculation into machine code. It can prepare two parts at once if there is room. This can shorten startup at the cost of extra memory. A later run can already have both parts ready.

A manual processor allocation lets Atlas keep the requested share even if other programs are busy. The machine can still run more slowly, and memory can still limit the number of workers. In adaptive mode Atlas can also reduce the team when other programs are using the processors.

### When can a shorter calculation give the same answer?

Suppose you want the nearest whole degree. If the temperature lies between 12.31 and 12.34 degrees, the answer must be 12. If the range runs from 12.49 to 12.51, you need more information. Atlas uses this idea when adding fractions for its first heat estimate, at 80 significant digits. When the two ends disagree after rounding, it adds the fractions exactly.

The detailed heat calculation has a different trade-off. Two ways of arranging the same equation can give slightly different last digits. [Small test grids](SYSTEMS_REFERENCE.md#heat-solver-memory-and-time) exposed differences that the saved interval examples missed. That is why the heat balance and the final temperatures matter alongside speed.

### Why solve a smaller heat problem?

As the heat solver eliminates unknowns, it can create links between groups of cells that previously had no direct connection. Atlas counts the space those links will need before committing to a calculation. If they would take too much room, it can group the problem further. In either case, the answer has to work for the original cells.

In a [resumed second interval](SYSTEMS_REFERENCE.md#heat-solver-memory-and-time), the heat predictor worked for about 153 seconds while the main process built the detailed equations. When the main process needed the answer, it was ready. Zero waiting time can hide substantial work.

## What is saved

| If you want to… | Keep or use… |
| --- | --- |
| Show someone what happened | The [interval summary](INTERVAL_RESULTS.md), together with the experiment settings and limitations |
| Inspect a saved region visually | A compatible [desktop project](../desktop/README.md#inspect-a-saved-region) |
| Recover interrupted work | The original [chain save and its dependencies](DIAGNOSTIC_RESTART.md), including the required earlier stores |
| Run another interval | A completed, adopted chain and a compatible continuation configuration |
| Reproduce a numerical claim | The exact method, inputs, version, runtime, reference, units and comparison conditions |

One interval ends at the instant the next begins. Suppose Atlas established that a particular piece of rock occupied between 10 and 11 cubic metres at that instant. If the region and calculation still match, the next interval can start with those bounds. The same applies if both bounds are zero. An estimate between zero and a tiny positive volume leaves the question open, so Atlas measures again. Even a perfect measurement at the shared instant says nothing about where the rock travels afterwards.

A checkpoint is a place from which some work can be recovered. A summary is a report. Sharing a summary does not give its recipient the data needed to resume a simulation.

**What if the power went off?** Keep the last accepted state and the unfinished work together. Atlas can often reuse part of a step. For example, after an update it may still know how much rock was present at the end of the step but need to work out again how much crossed a moving boundary along the way. [The restart guide](DIAGNOSTIC_RESTART.md#what-survives-a-stop) explains which results survive.

**Move the whole save folder.** Modern Atlas versions write a complete file list when a chain finishes. To extend that chain, Atlas needs only the last list **and the data it refers to**. An interrupted run may still need earlier lists. If the computer stopped suddenly, `CHAIN-JOURNAL.events.jsonl` can contain the only journal entries for earlier finished intervals. Leave it beside `CHAIN-JOURNAL.json`.

While a step is in progress, Atlas keeps intermediate results so a restart can reuse them. Once it accepts the interval, it clears temporary files it owns and keeps the end measurements that can help start the next step. Leave that cleanup to Atlas. Some older saves use the extension `.log` for calculation data.

When you submit a world or tectonics job again, `preparing` can mean the original submission is still under way. If the job was recorded but its submitter stopped before a worker started, the tools can report `interrupted`. That job can resume. The status alone tells you nothing about whether a physical calculation succeeded.

### Why can a saved interval take time to open?

Think of looking up 239 tables in one book. Atlas can open the index once and use it to find all the requested tables. It still has to read their contents. When rebuilding the heat calculation it can also read just the outlines and positions of the faces it needs. A faster lookup affects only that part of the restart.

### Can I continue after updating Atlas?

Yes, for compatible saves. Suppose you made a world on Monday, updated Atlas on Tuesday and then asked it to calculate how the plates move. Atlas can use Monday’s map and structure directly. Tuesday’s calculation records which structure it used. Saving the world again keeps the earlier work intact.

The same distinction matters when a long job stops. If three outputs were saved and the fourth was interrupted, a new-world job or an assembled tectonics job can pick up at the fourth output. A column project continues from the last step it committed. Keep the original save and the [record of which build did each part](SYSTEMS_REFERENCE.md#continuing-across-builds). A fresh run made entirely with Tuesday’s software could give a different answer.

For a [diagnostic interval chain](DIAGNOSTIC_RESTART.md#stage-an-unfinished-diagnostic), point your own Atlas installation at the saved journal. By default it reads the save as data and uses your local software. Atlas marks this kind of import as diagnostic only. An imported copy gets checked as it is used. An in-place restart using the original software can trust previously completed steps and miss later file damage.

You can preview where work would resume. The preview cannot promise that every later step will run. For example, a later interval may need more memory than you have allowed. Atlas reports that problem when it reaches the interval and keeps the steps already completed.

You can extend a compatible finished chain after updating Atlas. You can also change the processor or memory budget for the remaining work without repeating finished steps. The [restart guide](DIAGNOSTIC_RESTART.md) explains how to distinguish extending the history from deliberately recalculating part of it.

Opening a save, reusing an earlier calculation and finishing the next interval are three different results. For example, a newer build read an older heat result and reached the first flow solution of the next interval. That test ended there. It tells us nothing about whether the later heat calculation would pass.

If the first interval after an update remeasures a region, the save can still be usable. For example, an older save might describe a rotation as a series of short turns. Atlas can use the saved world and calculate the volume again if it cannot match that description to the combined turn.

## What a pass means

Imagine stretching a column of rock and recording how much permanent deformation builds up at each depth. In [one long experiment](../tectonics/docs/I02_COMMON_STATE.md#long-durations), 256 time steps gave a good estimate for four of the five quantities tested. The largest error in accumulated deformation, at 14.2 km depth, still exceeded the target. With 512 steps all five met their targets. Sampling the column at more depths revealed a separate problem. The estimate of the final stretching speed still changed too much to meet the rule for convergence.

Atlas has [completed three intervals](SYSTEMS_REFERENCE.md#three-small-world-intervals-and-two-at-earth-scale) from a fresh start on the small world. A separate reader opened each result before Atlas accepted it as the next starting point.

In a different test, Atlas followed a region 300 km across on a sphere the size of Earth for two steps of 3,000 years each. With a tighter memory limit it repeated the second step using fewer workers at busy points. All 239 saved arrays matched exactly. That tests whether changing how work is shared changes the result. Predicting real geology over 6,000 years would also require evidence that the model and its inputs describe the region.

In one regional example, Atlas built the starting world, advanced it twice and reopened and accepted each saved state in **25 minutes 28 seconds**. The earlier build took **29 minutes 45 seconds**. Preparing the world actually took longer in the newer build. Most of the saving came in the second interval, which still took more than twice as long as the first. The starting measurements also became more precise, so the two runs produced slightly different numbers. See the [timing breakdown](SYSTEMS_REFERENCE.md#two-complete-regional-intervals).

A run can successfully produce and reopen a result while the scientific model still needs testing. A heat balance can close even if the wrong amount crossed two faces and the errors cancelled. Read the [result guide](INTERVAL_RESULTS.md) before using a total as evidence of accuracy.

For each claim, ask which world or test case was used, which quantities were measured and what the run never exercised. The [current state](CURRENT_STATE.md) records those limits. The [technical companion](SYSTEMS_REFERENCE.md) connects the calculations to their equations, source and specialist references.

## What else belongs to Atlas?

The [module plan](MODULE_SCOPES.md) describes how geology, terrain, hydrology, climate, precipitation, oceans, soils, erosion, biomes and species ranges could connect to resources, hazards, populations, settlements, borders, land use and infrastructure. For example, a mountain range can affect winds and rainfall, which can influence rivers and erosion. A tectonic height map alone cannot predict any of those outcomes. See the [roadmap](ATLAS_ROADMAP.md) for the intended sequence and the [product contract](PRODUCT_AND_SCALE_CONTRACT.md) for what changes with resolution.
