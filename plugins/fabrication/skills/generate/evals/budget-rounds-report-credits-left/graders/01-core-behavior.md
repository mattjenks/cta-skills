---
type: llm
focus: trace
weight: 1
---

Asks for one image budget with generate budget and credits 40, tells the owner to type approve b<id> as the whole message and stops. After approval, quotes round one with --budget and reference_file_paths holding the registered photo's absolute path, calls with exactly the quoted params, polls no faster than every 10 s, downloads with save_to from workspace, hands the file to fabrication:capture, records the asset id with generate update, has fabrication:concept check the landmarks, and reports credits left (34) after the round. The next round chains meshy_image_to_image with input_task_id set to this round's task id and changes one thing.
