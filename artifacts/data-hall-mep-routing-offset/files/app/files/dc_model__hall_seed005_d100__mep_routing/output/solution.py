import ifcopenshell
import uuid
from datetime import datetime

def create_ifc_file():
    # Create a new IFC file
    ifc_file = ifcopenshell.file()

    # Create OwnerHistory
    owner_history = ifc_file.createIfcOwnerHistory(
        ifc_file.createIfcOrganization(),
        ifc_file.createIfcApplication(),
        IfcChangeActionEnum='NOCHANGE',
        LastModifiedDate=datetime.now(),
        LastModifyingUser=ifc_file.createIfcPersonAndOrganization()
    )

    # Create a project
    project = ifc_file.createIfcProject(
        GlobalId=str(uuid.uuid4()),
        OwnerHistory=owner_history,
        Name='My Project'
    )

    # Create a site
    site = ifc_file.createIfcSite(
        GlobalId=str(uuid.uuid4()),
        OwnerHistory=owner_history,
        Name='My Site'
    )

    # Create a building
    building = ifc_file.createIfcBuilding(
        GlobalId=str(uuid.uuid4()),
        OwnerHistory=owner_history,
        Name='My Building'
    )

    # Create a building storey
    building_storey = ifc_file.createIfcBuildingStorey(
        GlobalId=str(uuid.uuid4()),
        OwnerHistory=owner_history,
        Name='My Building Storey'
    )

    # Create IfcRelAggregates relationships
    ifc_file.createIfcRelAggregates(
        GlobalId=str(uuid.uuid4()),
        OwnerHistory=owner_history,
        Name='Site Aggregation',
        Description='Relates project to site',
        RelatingObject=project,
        RelatedObjects=[site]
    )

    ifc_file.createIfcRelAggregates(
        GlobalId=str(uuid.uuid4()),
        OwnerHistory=owner_history,
        Name='Building Aggregation',
        Description='Relates site to building',
        RelatingObject=site,
        RelatedObjects=[building]
    )

    ifc_file.createIfcRelAggregates(
        GlobalId=str(uuid.uuid4()),
        OwnerHistory=owner_history,
        Name='Storey Aggregation',
        Description='Relates building to storey',
        RelatingObject=building,
        RelatedObjects=[building_storey]
    )

    # Save the IFC file
    ifc_file.write('/app/files/dc_model__hall_seed005_d100__mep_routing/output/model.ifc')

if __name__ == '__main__':
    create_ifc_file()