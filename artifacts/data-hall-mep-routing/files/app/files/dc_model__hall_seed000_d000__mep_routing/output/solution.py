# Import required libraries
import ifcopenshell

# Read extracted information from notes.txt
with open('output/notes.txt', 'r') as file:
    notes = file.read()

# Create a new IFC model
model = ifcopenshell.file()

# Add a project element
project = model.by_type('IfcProject')[0]

# Add a site element
site = model.createIfcSite(project, Name='Site')

# Add a building element
building = model.createIfcBuilding(site, Name='Building')

# Save the IFC model
model.write('output/model.ifc')