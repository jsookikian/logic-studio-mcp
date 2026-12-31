## ADDED Requirements

### Requirement: Open Plugin Windows Are Reused Only for Unique Plugin Names
plugins.open_plugin and plugins.get_plugin_params SHALL reuse an already-open plugin window only when the requested plugin's resolved name occurs exactly once on the track. When the same plugin is inserted more than once, they SHALL close the open plugin windows and open the requested slot, so reads and writes act on the requested instance.

#### Scenario: Back-to-back writes across several Channel EQ instances on Bass
- **WHEN** set_plugin_param and get_plugin_params alternate between Bass slot 1 (Channel EQ), "Channel EQ#2" (slot 7), slot 7, and the Pultec
- **THEN** each write changes only the requested instance and the following read-back of that slot equals the requested value exactly
