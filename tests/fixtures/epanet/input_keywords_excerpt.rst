EPANET 2.2.0 User Manual, Appendix C.2 input_keywords.rst (excerpt: the four keyword sections and [JUNCTIONS]).

[ENERGY]
--------

**Purpose:**

  Defines parameters used to compute pumping energy and cost.

**Format:**

  ========== ========== ======================= =======
  **GLOBAL**            **PRICE/PATTERN/EFFIC** *value*
  **PUMP**   *PumpID*   **PRICE/PATTERN/EFFIC** *value*
  **DEMAND** **CHARGE** *value*
  ========== ========== ======================= =======

**Remarks:**

  a. Lines beginning with the keyword **GLOBAL** are used to set global
     default values of energy price, price pattern, and pumping efficiency
     for all pumps.

  b. Lines beginning with the keyword **PUMP** are used to override global
     defaults for specific pumps.

  c. Parameters are defined as follows:

     - **PRICE** = average cost per kW-hour,
     - **PATTERN** = ID label of time pattern describing how energy price
       varies with time,
     - **EFFIC** = either a single percent efficiency for global setting
       or the ID label of an efficiency curve for a specific pump,
     - **DEMAND CHARGE** = added cost per maximum kW usage during the
       simulation period.

  d. The default global pump efficiency is 75% and the default global
     energy price is 0.

  e. All entries in this section are optional. Items offset by slashes (/)
     indicate allowable choices.


**Example:**

::

  [ENERGY]
  GLOBAL  PRICE      0.05   ;Sets global energy price
  GLOBAL  PATTERN    PAT1   ;and time-of-day pattern
  PUMP    23 PRICE   0.10   ;Overrides price for Pump 23
  PUMP    23 EFFIC   E23    ;Assigns effic. curve to Pump 23


.. raw:: latex

    \newpage

.. only:: html

---------------------

..

[JUNCTIONS]
-----------

**Purpose:**

  Defines junction nodes contained in the network.

**Format:**

  One line for each junction containing:

    -  ID label
    -  Elevation, ft (m)
    -  Base demand flow (flow units) (optional)
    -  Demand pattern ID (optional)


**Remarks:**

  a. A [JUNCTIONS] section with at least one junction is required.

  b. If no demand pattern is supplied then the junction demand follows the
     Default Demand Pattern specified in the [OPTIONS] section or Pattern
     1 if no default pattern is specified. If the default pattern (or
     Pattern 1) does not exist, then the demand remains constant.

  c. Demands can also be entered in the [DEMANDS] section and include
     multiple demand categories per junction.



**Example:**

::

  [JUNCTIONS]
  ;ID    Elev.   Demand   Pattern
  ;------------------------------
  J1     100     50       Pat1
  J2     120     10              ;Uses default demand pattern
  J3     115                     ;No demand at this junction


.. raw:: latex

    \newpage

.. only:: html

---------------------

..


[OPTIONS]
---------

**Purpose:**

  Defines various simulation options.

**Formats:**

  .. tabularcolumns:: |\X{2}{5}|\X{2}{5}|\X{1}{10}|

  ===================== ============================== ========
  **UNITS**             **CFS/GPM/MGD/IMGD/AFD/**
                        **LPS/LPM/MLD/CMH/CMD**
  **HEADLOSS**          **H-W/D-W/C-M**
  **HYDRAULICS**        **USE/SAVE**                   filename
  **QUALITY**           **NONE/CHEMICAL/AGE/TRACE**    id
  **VISCOSITY**         value
  **DIFFUSIVITY**       value
  **SPECIFIC GRAVITY**  value
  **TRIALS**            value
  **ACCURACY**          value
  **HEADERROR**         value
  **FLOWCHANGE**        value
  **UNBALANCED**        **STOP/CONTINUE/CONTINUE**     n
  **PATTERN**           id
  **DEMAND MODEL**      **DDA/PDA**
  **MINIMUM PRESSURE**  value
  **REQUIRED PRESSURE** value
  **PRESSURE EXPONENT** value
  **DEMAND MULTIPLIER** value
  **EMITTER EXPONENT**  value
  **TOLERANCE**         value
  **MAP**               filename
  ===================== ============================== ========


**Definitions:**

  **UNITS** sets the units in which flow rates are expressed where:

    | **CFS** = cubic feet per second
    | **GPM** = gallons per minute
    | **MGD** = million gallons per day
    | **IMGD** = Imperial MGD
    | **AFD** = acre-feet per day
    | **LPS** = liters per second
    | **LPM** = liters per minute
    | **MLD** = million liters per day
    | **CMH** = cubic meters per hour
    | **CMD** = cubic meters per day

  For **CFS, GPM, MGD, IMGD**, and **AFD** other input quantities are
  expressed in US Customary Units. If flow units are in liters or cubic
  meters then Metric Units must be used for all other input quantities
  as well. (See Appendix A. Units of Measurement). The default flow units are **GPM**.

  **HEADLOSS* selects a formula to use for computing head loss for
  flow through a pipe. The choices are the Hazen-Williams (**H-W**),
  Darcy-Weisbach (**D-W**), or Chezy-Manning (**C-M**) formulas. The
  default is **H-W**.

  **HYDRAULICS** option allows you to either **SAVE** the current
  hydraulics solution to a file or **USE** a previously saved
  hydraulics solution. This is useful when studying factors that only
  affect water quality behavior.

  **QUALITY** selects the type of water quality analysis to perform.
  The choices are **NONE, CHEMICAL, AGE**, and **TRACE**. In place of
  **CHEMICAL** the actual name of the chemical can be used followed by
  its concentration units (e.g., **CHLORINE mg/L**). If **TRACE** is
  selected it must be followed by the ID label of the node being
  traced. The default selection is **NONE** (no water quality analysis).

  **VISCOSITY** is the kinematic viscosity of the fluid being modeled
  relative to that of water at 20 deg. C (1.0 centistoke). The default value is 1.0.

  **DIFFUSIVITY** is the molecular diffusivity of the chemical being
  analyzed relative to that of chlorine in water. The default value is
  1.0. Diffusivity is only used when mass transfer limitations are
  considered in pipe wall reactions. A value of 0 will cause EPANET to ignore mass transfer limitations.

  **SPECIFIC GRAVITY** is the ratio of the density of the fluid being modeled to that of water at 4 deg. C (unitless).

  **TRIALS** are the maximum number of trials used to solve network hydraulics at each hydraulic time step of a simulation. The default
  is 200.

  **ACCURACY** prescribes the convergence criterion that determines when a hydraulic solution has been reached. The trials end when the
  sum of all flow changes from the previous solution divided by the total flow in all links is less than this number. The default is 0.001.

  **HEADERROR** augments **ACCURACY** option. Sets the maximum head loss error that any network link can have for hydraulic convergence to occur.
  A link's head loss error is the difference between the head loss found as a function of computed flow in the link (such as by the Hazen-Williams equation for a pipe) and the difference in computed
  heads for the link's end nodes. The units of this parameter are feet (US) or meters (SI). The default value of 0 indicates that no
  head error limit applies.

  **FLOWCHANGE** augments the **ACCURACY** option. Sets the largest change in flow that any network 
  element (link, emitter, or pressure driven demand) can have for hydraulic convergence to occur. It
  is specified in whatever flow units the project is using. The default value of 0 indicates that no flow change limit applies.

  **UNBALANCED** determines what happens if a hydraulic solution cannot be reached within the prescribed 
  number of **TRIALS** at some hydraulic time step into the simulation. **"STOP"** will halt the
  entire analysis at that point. **"CONTINUE"** will continue the analysis with a warning message 
  issued. **"CONTINUE n"** will continue the search for a solution for another "n" trials with the
  status of all links held fixed at their current settings. The simulation will be continued at this 
  point with a message issued about whether convergence was achieved or not. The default choice is **"STOP"**.

  **PATTERN** provides the ID label of a default demand pattern to be applied to all junctions where no 
  demand pattern was specified. If no such pattern exists in the [PATTERNS] section then by default 
  the pattern consists of a single multiplier equal to 1.0. If this option is not used, then the 
  global default demand pattern has a label of "1".

  **DEMAND MULTIPLIER** is used to adjust the values of baseline demands for all junctions and all 
  demand categories. For example, a value of 2 doubles all baseline demands, while a value of 0.5 
  would halve them. The default value is 1.0.

  **DEMAND MODEL** determines nodal demand model -- Demand Driven Analysis (**DDA**) or Pressure Driven 
  Analysis (**PDA**). DDA assumes a nodal demand at a given point in time is a fixed value :math:`D`. 
  This sometimes results in hydraulic solutions with negative pressures (a physical impossibility).
  PDA assumes the demand delivered, :math:`d`, is a function of nodal pressure, :math:`p`, as follows:

    .. math::
       d = D \left[ \frac{p - P_{min}}{P_{req} - P_{min}} \right]^{Pexp}

  where :math:`D` is the full demand required, :math:`Pmin` is the pressure below which demand is zero, 
  :math:`Preq` is the pressure required to deliver the full required demand and :math:`Pexp` is an 
  exponent. The units of the pressures are psi (US) or meters (SI). When :math:`p < Pmin` demand is 0 
  and when :math:`p > Preq` demand equals :math:`D`. The default value is **DDA**.

  **MINIMUM PRESSURE** specifies the value for :math:`Pmin`. Default value is 0.0.

  **REQUIRED PRESSURE** specifies the value for :math:`Preq`. Default value is 0.1.

  **PRESSURE EXPONENT** specifies the value for :math:`Pexp`. Default value is 0.5.

  **EMITTER EXPONENT** specifies the power to which the pressure at a junction is raised when computing 
  the flow issuing from an emitter. The default is 0.5.

  **MAP** is used to supply the name of a file containing coordinates of the network's nodes so that a 
  map of the network can be drawn. It is not used for any hydraulic or water quality computations.

  **TOLERANCE** is the difference in water quality level below which one can say that one parcel of 
  water is essentially the same as another. The default is 0.01 for all types of quality analyses
  (chemical, age (measured in hours), or source tracing (measured in percent)).

**Remarks:**

  a. All options assume their default values if not explicitly specified
     in this section.

  b. Items offset by slashes (/) indicate allowable choices.


**Example:**

::

  [OPTIONS]
  UNITS        CFS
  HEADLOSS     D-W
  QUALITY      TRACE   Tank23
  UNBALANCED   CONTINUE   10


.. raw:: latex

    \newpage

.. only:: html

---------------------

..

[REPORT]
--------

**Purpose:**

  Describes the contents of the output report produced from a simulation.

**Format:**

  ============ ============================== ===============
  **PAGESIZE** value
  **FILE**     filename
  **STATUS**   **YES/NO/FULL**
  **SUMMARY**  **YES/NO**
  **ENERGY**   **YES/NO**
  **NODES**    **NONE/ALL/**/node1 node2 ...
  **LINKS**    **NONE/ALL/**/link1 link2 ...
  parameter    **YES/NO**
  parameter    **BELOW/ABOVE/PRECISION**      value
  ============ ============================== ===============


**Definitions:**

  **PAGESIZE** sets the number of lines written per page of the output report. The default is 0, meaning that no line limit 
  per page is in effect.

  **FILE** supplies the name of a file to which the output report will 
  be written (ignored by the Windows version of EPANET).

  **STATUS** determines whether a hydraulic status report should be
  generated. If **YES** is selected the report will identify all
  network components that change status during each time step of the
  simulation. If **FULL** is selected, then the status report will also
  include information from each trial of each hydraulic analysis. This
  level of detail is only useful for de-bugging networks that become
  hydraulically unbalanced. The default is **NO**.

  **SUMMARY** determines whether a summary table of number of network
  components and key analysis options is generated. The default is **YES**.

  **ENERGY** determines if a table reporting average energy usage and cost for each pump 
  is provided. The default is NO.

  **NODES** identifies which nodes will be reported on. You can either
  list individual node ID labels or use the keywords **NONE** or
  **ALL**. Additional **NODES** lines can be used to continue the list. The default is **NONE**.

  **LINKS** identifies which links will be reported on. You can either list individual link ID 
  labels or use the keywords **NONE** or **ALL**. Additional **LINKS** lines can be used to continue 
  the list. The default is **NONE**.

  The “parameter” reporting option is used to identify which quantities
  are reported on, how many decimal places are displayed, and what kind
  of filtering should be used to limit output reporting. Node
  parameters that can be reported on include:

    - **Elevation**
    - **Demand**
    - **Head**
    - **Pressure**
    - **Quality.**

  Link parameters include:

    - **Length**
    - **Diameter**
    - **Flow**
    - **Velocity**
    - **Headloss**
    - **Position** (same as status – open, active, closed)
    - **Setting** (Roughness for pipes, speed for pumps, pressure/flow setting for valves)
    - **Reaction** (reaction rate)
    - **F-Factor** (friction factor).


  The default quantities reported are **Demand, Head, Pressure**, and
  **Quality** for nodes and **Flow, Velocity**, and **Headloss** for links. The default precision
  is two decimal places.

**Remarks:**

  a. All options assume their default values if not explicitly specified
     in this section.

  b. Items offset by slashes (/) indicate allowable choices.

  c. The default is to not report on any nodes or links, so a **NODES** or
     **LINKS** option must be supplied if you wish to report results for
     these items.

  d. For the Windows version of EPANET, the only [REPORT] option
     recognized is **STATUS**. All others are ignored.


**Example:**

  The following example reports on nodes N1, N2, N3, and N17 and all
  links with velocity above 3.0. The standard node parameters (Demand,
  Head, Pressure, and Quality) are reported on while only Flow,
  Velocity, and F-Factor (friction factor) are displayed for links.

::

  [REPORT]
  NODES N1 N2 N3 N17
  LINKS ALL
  FLOW YES
  VELOCITY PRECISION 4
  F-FACTOR PRECISION 4
  VELOCITY ABOVE 3.0


.. raw:: latex

    \newpage

.. only:: html

---------------------

..


[TIMES]
-------

**Purpose:**

  Defines various time step parameters used in the simulation.

**Format:**

  ====================== =======================================
  **DURATION**           Value (units)
  **HYDRAULIC TIMESTEP** Value (units)
  **QUALITY TIMESTEP**   Value (units)
  **RULE TIMESTEP**      Value (units)
  **PATTERN TIMESTEP**   Value (units)
  **PATTERN START**      Value (units)
  **REPORT TIMESTEP**    Value (units)
  **REPORT START**       Value (units)
  **START CLOCKTIME**    Value (**AM/PM**)
  ---------------------- ---------------------------------------
  **STATISTIC**          **NONE/AVERAGED/MINIMUM/MAXIMUM/RANGE**
  ====================== =======================================

**Definitions:**

  **DURATION** is the duration of the simulation. Use 0 to run a single
  period snapshot analysis. The default is 0.

  **HYDRAULIC TIMESTEP** determines how often a new hydraulic state of
  the network is computed. If greater than either the **PATTERN** or
  **REPORT** time step it will be automatically reduced. The default is 1 hour.

  **QUALITY TIMESTEP** is the time step used to track changes in water
  quality throughout the network. The default is 1/10 of the hydraulic time step.

  **RULE TIMESTEP** is the time step used to check for changes in system status due 
  to activation of rule-based controls between hydraulic time steps. The default is 1/10 of the hydraulic time step.

  **PATTERN TIMESTEP** is the interval between time periods in all time patterns. The default is 1 hour.

  **PATTERN START** is the time offset at which all patterns will start. For example, a value of 6 hours
  would start the simulation with each pattern in the time period that corresponds to hour 6. The default is 0.

  **REPORT TIMESTEP** sets the time interval between which output results are reported. The default is 1 hour.

  **REPORT START** is the length of time into the simulation at which output results begin to be reported. The default is 0.

  **START CLOCKTIME** is the time of day (e.g., 3:00 PM) at which the simulation begins. The default is 12:00 AM midnight.

  **STATISTIC** determines what kind of statistical post-processing should be done on the time series of
  simulation results generated. **AVERAGED** reports a set of time-averaged results, **MINIMUM** reports
  only the minimum values, **MAXIMUM** the maximum values, and **RANGE** reports the difference between
  the minimum and maximum values. **NONE** reports the full time series for all quantities for all nodes and links and is the default.

**Remarks:**

  a. Units can be **SECONDS (SEC), MINUTES (MIN), HOURS**, or **DAYS**. The default is hours.

  b. If units are not supplied, then time values can be entered as decimal hours or in hours:minutes notation.

  c. All entries in the [TIMES] section are optional. Items offset by slashes (/) indicate allowable choices.


**Example:**

::

  [TIMES]
  DURATION           240 HOURS
  QUALITY TIMESTEP   3 MIN
  REPORT START       120
  STATISTIC          AVERAGED
  START CLOCKTIME    6:00 AM


.. raw:: latex

    \newpage

.. only:: html

---------------------

..


