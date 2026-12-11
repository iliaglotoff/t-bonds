"""Pinned CPU models used in the separate BondBERT experiment."""
import json
import subprocess
import sys
from pathlib import Path
import os

MODELS = {
    "ruen": ("Helsinki-NLP/opus-mt-ru-en", "fbd6dc73284f95536648512cc21d57f19191961a"),
    "bondbert": ("AveChris/bondbert", "aff04ee2197ceb21e550337d7fb9bc551c8db233"),
}


def transform(stage, texts):
    import torch
    from transformers import AutoModelForSeq2SeqLM, AutoModelForSequenceClassification, AutoTokenizer

    torch.set_num_threads(2)
    repo, revision = MODELS[stage]
    source = str(Path(os.environ["NEWS_MODEL_DIR"]) / stage) if os.getenv("NEWS_MODEL_DIR") else repo
    tokenizer = AutoTokenizer.from_pretrained(source, revision=revision)
    cls = AutoModelForSeq2SeqLM if stage == "ruen" else AutoModelForSequenceClassification
    model = cls.from_pretrained(source, revision=revision).eval()
    output = []
    with torch.inference_mode():
        for start in range(0, len(texts), 8):
            batch = texts[start:start + 8]
            if stage == "ruen":
                inputs = tokenizer(batch, padding=True, return_tensors="pt", truncation=True, max_length=128)
                generated = model.generate(**inputs, num_beams=3, max_new_tokens=110)
                output.extend(tokenizer.batch_decode(generated, skip_special_tokens=True))
            else:
                scores = model(**tokenizer(batch, padding=True, return_tensors="pt")).logits.softmax(1)
                output.extend((scores[:, 2] - scores[:, 0]).tolist())
    return output


def headline_ndi(titles):
    if not titles:
        return []
    # Waiting for each process to exit releases native weights and PyTorch's allocator.
    payload = json.dumps(titles)
    for stage in MODELS:
        result = subprocess.run([sys.executable, "-m", "radar.encoder", stage], input=payload,
                                stdout=subprocess.PIPE, text=True, check=True)
        payload = result.stdout
    return json.loads(payload)


if __name__ == "__main__":
    json.dump(transform(sys.argv[1], json.load(sys.stdin)), sys.stdout)
