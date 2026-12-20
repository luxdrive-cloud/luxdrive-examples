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
