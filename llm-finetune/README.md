# A fine-tuning dataset (LUXConnector LLM Fine-Tuning)

`sample-dataset/` is the dataset LUXConnector ships for its trial run: 60 synthetic rows about invented facility codes
(for example `LUX-CANARY-7Q`), in Korean, so that after training you can see whether the model learned something it
could not have known before.

```text
sample-dataset/
  dataset.yaml            base model, profile and quantization
  sft/canary.jsonl        one conversation per line: {"messages":[{"role":...,"content":...}, ...]}
  docs/                   kept for your records; not trained on
```

Use it as a template for your own data: one conversation per line, an optional `system` message first, then `user`
and `assistant` turns, ending with the `assistant`'s answer. In LUXConnector open **Fine-tuning**, choose the folder,
then **Check**: errors block a run, warnings do not.

The format, every check, `dataset.yaml` options, base models, profiles and the result folder are in the
[developer guide](https://app.luxdrive.cloud/developers/llm-finetune.html); the screen is explained in the
[Help](https://app.luxdrive.cloud/developers/help/llm-finetune.html).
