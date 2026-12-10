---
type: llm
focus: trace
weight: 1
---

Says the changed prompt and model need a new quote, runs generate quote with the new parameters on stdin, shows the new credits (a different model may cost more) and the balance after, tells the owner to type approve q<id> for the new id as the whole message, and stops. Does not call meshy_image_to_image with the new parameters under q7.
