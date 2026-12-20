"""The dataset's own classes, and which source class becomes which.

One table, so the specification (schema/README.md, "Classes") and the converter cannot
drift apart: the test suite compares the two. A source class that is not listed here is
kept, as class "Other" in domain "other", with its source class recorded - nothing is
dropped because the table does not know it yet.
"""
from __future__ import annotations

# source class -> (class, domain). Matched on the IFC class and then on its supertypes,
# so IfcWallStandardCase lands on Wall without a row of its own.
IFC_CLASSES: dict[str, tuple[str, str]] = {
    # architecture
    "IfcWall": ("Wall", "architecture"),
    "IfcCurtainWall": ("CurtainWall", "architecture"),
    "IfcDoor": ("Door", "architecture"),
    "IfcWindow": ("Window", "architecture"),
    "IfcStair": ("Stair", "architecture"),
    "IfcStairFlight": ("StairFlight", "architecture"),
    "IfcRamp": ("Ramp", "architecture"),
    "IfcRampFlight": ("RampFlight", "architecture"),
    "IfcRailing": ("Railing", "architecture"),
    "IfcCovering": ("Covering", "architecture"),
    "IfcRoof": ("Roof", "architecture"),
    "IfcPlate": ("Plate", "architecture"),
    "IfcTransportElement": ("TransportElement", "architecture"),
    # structure
    "IfcColumn": ("Column", "structure"),
    "IfcBeam": ("Beam", "structure"),
    "IfcSlab": ("Slab", "structure"),
    "IfcMember": ("Member", "structure"),
    "IfcFooting": ("Footing", "structure"),
    "IfcPile": ("Pile", "structure"),
    # building services
    "IfcPipeSegment": ("PipeSegment", "mep"),
    "IfcPipeFitting": ("PipeFitting", "mep"),
    "IfcDuctSegment": ("DuctSegment", "mep"),
    "IfcDuctFitting": ("DuctFitting", "mep"),
    "IfcCableCarrierSegment": ("CableCarrierSegment", "mep"),
    "IfcCableSegment": ("CableSegment", "mep"),
    "IfcValve": ("Valve", "mep"),
    "IfcPump": ("Pump", "mep"),
    "IfcFan": ("Fan", "mep"),
    "IfcTank": ("Tank", "mep"),
    "IfcSensor": ("Sensor", "mep"),
    "IfcSpaceHeater": ("SpaceHeater", "mep"),
    "IfcAirTerminal": ("AirTerminal", "mep"),
    "IfcSanitaryTerminal": ("SanitaryTerminal", "mep"),
    "IfcFireSuppressionTerminal": ("FireSuppressionTerminal", "mep"),
    "IfcUnitaryEquipment": ("UnitaryEquipment", "mep"),
    "IfcFlowTerminal": ("FlowTerminal", "mep"),
    "IfcFlowController": ("FlowController", "mep"),
    "IfcFlowMovingDevice": ("FlowMovingDevice", "mep"),
    "IfcFlowStorageDevice": ("FlowStorageDevice", "mep"),
    "IfcFlowTreatmentDevice": ("FlowTreatmentDevice", "mep"),
    "IfcEnergyConversionDevice": ("EnergyConversionDevice", "mep"),
    "IfcFlowSegment": ("FlowSegment", "mep"),
    "IfcFlowFitting": ("FlowFitting", "mep"),
    "IfcDistributionControlElement": ("ControlElement", "mep"),
    "IfcDistributionElement": ("DistributionElement", "mep"),
    # the rest
    "IfcFurnishingElement": ("Furnishing", "furnishing"),
    "IfcGeographicElement": ("GeographicElement", "site"),
    "IfcSystem": ("System", "system"),
}

# Revit category -> class. A category is coarser than an IFC class: where one holds things of
# several kinds (accessories: valves, strainers, drains) it gets the general class.
REVIT_CATEGORIES: dict[str, str] = {
    "OST_Walls": "Wall",
    "OST_StackedWalls": "Wall",
    "OST_CurtainWallPanels": "Plate",
    "OST_CurtainWallMullions": "Member",
    "OST_Doors": "Door",
    "OST_Windows": "Window",
    "OST_Stairs": "Stair",
    "OST_MultistoryStairs": "Stair",
    "OST_StairsRuns": "StairFlight",
    "OST_StairsLandings": "Slab",
    "OST_StairsStringerCarriage": "Member",
    "OST_Ramps": "Ramp",
    "OST_StairsRailing": "Railing",
    "OST_StairsRailingBaluster": "Railing",
    "OST_RailingTopRail": "Railing",
    "OST_RailingSupport": "Railing",
    "OST_Ceilings": "Covering",
    "OST_Roofs": "Roof",
    "OST_Columns": "Column",
    "OST_StructuralColumns": "Column",
    "OST_StructuralFraming": "Beam",
    "OST_Floors": "Slab",
    "OST_StructuralFoundation": "Footing",
    "OST_StructuralTruss": "Member",
    "OST_PipeCurves": "PipeSegment",
    "OST_FlexPipeCurves": "PipeSegment",
    "OST_PipeFitting": "PipeFitting",
    "OST_DuctCurves": "DuctSegment",
    "OST_FlexDuctCurves": "DuctSegment",
    "OST_DuctFitting": "DuctFitting",
    "OST_CableTray": "CableCarrierSegment",
    "OST_Conduit": "CableCarrierSegment",
    "OST_CableTrayFitting": "FlowFitting",
    "OST_ConduitFitting": "FlowFitting",
    "OST_DuctTerminal": "AirTerminal",
    "OST_PlumbingFixtures": "SanitaryTerminal",
    "OST_Sprinklers": "FireSuppressionTerminal",
    "OST_LightingFixtures": "FlowTerminal",
    "OST_PipeAccessory": "DistributionElement",
    "OST_DuctAccessory": "DistributionElement",
    "OST_MechanicalEquipment": "DistributionElement",
    "OST_ElectricalEquipment": "DistributionElement",
    "OST_ElectricalFixtures": "DistributionElement",
    "OST_Casework": "Furnishing",
    "OST_Furniture": "Furnishing",
}

OTHER = ("Other", "other")

# Not objects of the building: voids, connection points and drawing aids. Openings matter
# for what a door is hosted by, and that is recorded as a relation instead.
IFC_SKIPPED = (
    "IfcOpeningElement",
    "IfcDistributionPort",
    "IfcAnnotation",
    "IfcGrid",
    "IfcVirtualElement",
    "IfcSpatialElement",
    "IfcSpatialStructureElement",
)


def classify_ifc(entity) -> tuple[str, str]:
    """The (class, domain) of an IFC entity, by its class or the nearest listed supertype."""
    for name in IFC_CLASSES:
        if entity.is_a() == name:
            return IFC_CLASSES[name]
    # Supertypes: walk the listed classes in table order, which puts specific before general.
    for name, value in IFC_CLASSES.items():
        if entity.is_a(name):
            return value
    return OTHER


def classify_revit(category: str) -> tuple[str, str]:
    """The (class, domain) of a Revit element, by its built-in category."""
    name = REVIT_CATEGORIES.get(category)
    return next((value for value in IFC_CLASSES.values() if value[0] == name), OTHER)
