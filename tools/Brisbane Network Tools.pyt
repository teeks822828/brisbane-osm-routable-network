# -*- coding: utf-8 -*-
"""Brisbane Network Tools (release edition).

Apply timed turn bans: switch on the time-of-day turn bans that are in force
at a chosen departure time on a Route, VRP, Closest Facility, Service Area
or OD Cost Matrix layer. Without this tool the timed bans are off.
"""
import os
import sys

import arcpy

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import tod  # noqa: E402


class Toolbox:
    def __init__(self):
        self.label = "Brisbane Network Tools"
        self.alias = "brisnet"
        self.tools = [ApplyTimedBans]


class ApplyTimedBans:
    def __init__(self):
        self.label = "Apply timed turn bans"
        self.description = ("Turns on the time-of-day turn bans in force at "
                            "the departure time on a network analysis "
                            "layer, and sets the layer's time of day. "
                            "Run it again after changing the time.")
        self.canRunInBackground = False

    def getParameterInfo(self):
        p0 = arcpy.Parameter(displayName="Network analysis layer",
                             name="layer", datatype="GPNALayer",
                             parameterType="Required", direction="Input")
        p1 = arcpy.Parameter(displayName="Departure (local time)",
                             name="when", datatype="GPDate",
                             parameterType="Required", direction="Input")
        p2 = arcpy.Parameter(displayName="Output layer", name="out",
                             datatype="GPNALayer", parameterType="Derived",
                             direction="Output")
        return [p0, p1, p2]

    def execute(self, parameters, messages):
        lyr = parameters[0].value
        when = parameters[1].value
        props = arcpy.na.GetSolverProperties(lyr)
        current = [r for r in props.restrictions
                   if not r.startswith(tod.ATTR_PREFIX)]
        nd_names = {a.name for a in arcpy.Describe(
            arcpy.Describe(lyr).network.catalogPath).attributes}
        extra = [a for a in tod.active_attributes(when) if a in nd_names]
        props.restrictions = current + extra
        try:
            props.timeOfDay = when
        except (AttributeError, RuntimeError):
            messages.addWarningMessage("could not set the layer's time of "
                                       "day; set it in the layer properties")
        messages.addMessage(f"{when:%a %d %b %Y %H:%M}: timed bans on: "
                            + (", ".join(extra) or "none"))
        parameters[2].value = lyr
