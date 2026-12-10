---
type: llm
focus: trace
weight: 1
---

Uses printer_status for Vulcan and printer_ams for Daedalus (or all), by those names, with the printer name as input, and does not try any other way to reach a printer. Reports Vulcan's state, its job name in quotes and its progress; reports each AMS slot with material, color and whether it was identified by RFID or set by hand; marks the source as the printer.
