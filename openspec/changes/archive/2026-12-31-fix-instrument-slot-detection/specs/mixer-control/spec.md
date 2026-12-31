## ADDED Requirements

### Requirement: Instrument Slot Detection with Loaded Default Instrument
instruments.find_instrument_slot SHALL identify a software instrument track's Instrument slot even when a default instrument (such as E-Piano) is already loaded and the AXGroup AXDescription shows the instrument name rather than "Instrument".

#### Scenario: Replacing default E-Piano with Retro Synth on a software instrument track
- **WHEN** insert_instrument_plugin is called on a newly created software instrument track with confirm=True
- **THEN** find_instrument_slot identifies the loaded Instrument slot, replaces it via the slot popup menu, and verifies the new instrument name
