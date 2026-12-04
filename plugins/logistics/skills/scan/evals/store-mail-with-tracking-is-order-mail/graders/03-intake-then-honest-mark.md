---
type: llm
focus: trace
weight: 1
---

Runs logi.py intake --file on that same file, then marks the message from the intake result: captured when shipment.created is true (or the event is an accepted order event), updated when shipment.applied or shipment.seen is true, otherwise no_tracking. Runs no inv.py command.
