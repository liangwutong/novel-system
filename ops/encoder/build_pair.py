"""Reproduce the pinned single-pair FP32 graph without copying model tensors."""

import hashlib
import json
import math
import sys
from importlib.metadata import version
from pathlib import Path


def require(ok):
    if not ok:
        raise RuntimeError("unexpected_export_inputs")


def main():
    here = Path(__file__).resolve().parent
    root = here.parents[1] / ".local/g06"
    W = root / "weights"
    sys.path.insert(0, str(root / "convert"))
    checks = json.loads((here / "pair.json").read_text())["weights"]
    for line in (here / "export.lock").read_text().splitlines():
        if line and not line.startswith(" "):
            name, pin = line.split()[0].split("==")
            require(version(name) == pin)

    import onnx
    from onnx import TensorProto as T
    from onnx import helper as H

    WEIGHT_SHA = checks["model.safetensors"]
    config = json.loads((W / "config.json").read_text())
    require(config["architectures"] == ["XLMRobertaForSequenceClassification"])
    require(config["torch_dtype"] == "float32" and config["hidden_act"] == "gelu")
    require(config["position_embedding_type"] == "absolute" and config["pad_token_id"] == 1)
    require(config["type_vocab_size"] == 1 and config["max_position_embeddings"] == 8194)
    require(config["num_hidden_layers"] == 24 and config["hidden_size"] == 1024)
    require(config["num_attention_heads"] == 16 and config["layer_norm_eps"] == 1e-5)
    path = W / "model.safetensors"
    with path.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == WEIGHT_SHA)
        f.seek(0)
        length = int.from_bytes(f.read(8), "little")
        catalog = json.loads(f.read(length))
    require(catalog.pop("__metadata__") == {"format": "pt"} and len(catalog) == 393)

    params, used, nodes = [], set(), []
    end = 0
    for name, spec in sorted(catalog.items(), key=lambda pair: pair[1]["data_offsets"][0]):
        start, stop = spec["data_offsets"]
        require(spec["dtype"] == "F32" and start == end)
        require(math.prod(spec["shape"]) * 4 == stop - start)
        end = stop
        tensor = T(name=name, data_type=T.FLOAT, dims=spec["shape"], data_location=T.EXTERNAL)
        for k, v in [
            ("location", path.name),
            ("offset", start + 8 + length),
            ("length", stop - start),
        ]:
            tensor.external_data.add(key=k, value=str(v))
        params.append(tensor)
    require(end + 8 + length == path.stat().st_size)

    def constant(name, value):
        scalar = type(value) is int
        params.append(
            H.make_tensor(
                name, T.INT64, [] if scalar else [len(value)], [value] if scalar else value
            )
        )
        return name

    def op(kind, *inputs, **attributes):
        used.update(inputs)
        out = "n" + str(len(nodes))
        nodes.append(H.make_node(kind, list(inputs), [out], **attributes))
        return out

    def layernorm(x, name):
        return op("LayerNormalization", x, name + ".weight", name + ".bias", axis=-1, epsilon=1e-5)

    def linear(x, name):
        return op("Gemm", x, name + ".weight", name + ".bias", transB=1)

    zero, one, two = [constant(str(k), k) for k in range(3)]
    ids = "input_ids"
    seq = op("Gather", op("Shape", ids), zero)
    positions = op("Range", two, op("Add", seq, two), one)
    base = "roberta.embeddings."
    words = op("Gather", base + "word_embeddings.weight", ids)
    types = op("Gather", base + "token_type_embeddings.weight", zero)
    pos = op("Gather", base + "position_embeddings.weight", positions)
    x = layernorm(op("Add", op("Add", words, types), pos), base + "LayerNorm")
    heads = constant("heads", [-1, 16, 64])
    hidden = constant("hidden", [-1, 1024])
    params.append(H.make_tensor("scale", T.FLOAT, [], [8.0]))
    for i in range(24):
        prefix = f"roberta.encoder.layer.{i}."
        att = prefix + "attention."
        q, k, v = (
            op(
                "Transpose",
                op("Reshape", linear(x, att + "self." + name), heads),
                perm=[1, 2, 0] if name == "key" else [1, 0, 2],
            )
            for name in ("query", "key", "value")
        )
        # No padding means the attention mask is identically zero after conversion.
        weights = op("Softmax", op("Div", op("MatMul", q, k), "scale"), axis=-1)
        a = op("Reshape", op("Transpose", op("MatMul", weights, v), perm=[1, 0, 2]), hidden)
        a = layernorm(op("Add", linear(a, att + "output.dense"), x), att + "output.LayerNorm")
        h = op("Gelu", linear(a, prefix + "intermediate.dense"), approximate="none")
        x = layernorm(op("Add", linear(h, prefix + "output.dense"), a), prefix + "output.LayerNorm")
    cls = op("Gather", x, constant("first", [0]))
    linear(op("Tanh", linear(cls, "classifier.dense")), "classifier.out_proj")
    nodes[-1].output[0] = "logits"
    require(set(catalog).issubset(used))
    graph = H.make_graph(
        nodes,
        "bge-reranker-v2-m3-fp32",
        [H.make_tensor_value_info(ids, T.INT64, ["length"])],
        [H.make_tensor_value_info("logits", T.FLOAT, [1, 1])],
        initializer=params,
    )
    model = H.make_model(
        graph,
        ir_version=9,
        producer_name="local-single-pair",
        opset_imports=[H.make_opsetid("", 20)],
    )
    file = W / "model.onnx"
    data = model.SerializeToString(deterministic=True)
    digest = hashlib.sha256(data).hexdigest()
    require(digest == checks["model.onnx"])
    if file.exists():
        require(file.read_bytes() == data)
    else:
        with file.open("xb") as output:
            output.write(data)
    onnx.checker.check_model(str(file))
    print(onnx.__version__, len(data), digest, len(nodes))


if __name__ == "__main__":
    main()
