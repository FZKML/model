"""Where FZKML/fzkml states its numeric and privacy contracts, and where its code repeats them.

Paths and patterns were written against 43ba32a1e23ef7ad7aa336f59d28cf1d8fce1ccf and still match at
43bece7ce2fbd7d86bfeb7ef1dfe7cde32b54e37. At another commit
a pattern that no longer matches becomes an unknown node, not a silent pass.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .extract import Contract, Obligation, Rule, Source, Value, build
from .graph import Graph

NUM, PRIV, SENS, M0 = "fzknum", "fzk-private", "sensitivity-pilot-a1", "m0-relation"
AGG = "protected-aggregation"
JSON, PROSE = "specs/numeric-contract-v1.json", "specs/NUMERIC-CONTRACT.md"
ORACLE, GOLDEN = "reference/numeric.py", "src/fzkml_assurance/golden.py"
HOST, CIRCUIT = "crates/fzkml-core/src/lib.rs", "crates/fzkml-core/src/proof.rs"
VECTORS = "crates/fzkml-core/tests/numeric_vectors.rs"
DOMAIN = "crates/fzkml-core/tests/numeric_whole_domain.rs"
DOMAIN_PY = "tests/test_numeric_domain.py"
PRIVATE_JSON, PRIVATE = "specs/private-transition-v1.json", "crates/fzkml-core/src/private.rs"
TRANSCRIPT = "reference/private_transcript.py"
AGGREGATION, SECURE = "specs/aggregation-v2.json", "crates/fzkml-core/src/aggregation/"
SENSITIVITY, STATE = "python/fzkml_math/pilot_sensitivity.py", "python/fzkml_math/state_v2.py"

CONTRACTS = (
    Contract(NUM, JSON, r'"contract_version": "([^"]+)"'),
    Contract(PRIV, PRIVATE_JSON, r'"contract_version": "([^"]+)"'),
    Contract(SENS, "specs/privacy/sensitivity-pilot-a1-v1.json", r'"version": "([^"]+)"'),
    Contract(AGG, AGGREGATION, r'"version": "([^"]+)"'),
    Contract(M0, "specs/m0/relation-v0.1.md", r"^# Standalone local transition relation, version (\S+)"),
)

_MODES = {
    "round rational to nearest integer; exact half-way ties choose even integer": "nearest_ties_even",
    # Python's round() on a Fraction is defined as ties to even.
    "round(Fraction(numerator, sum(counts)))": "nearest_ties_even",
    "2 * r > d || (2 * r == d && q.rem_euclid(2) == 1)": "nearest_ties_even",
    "2 * r >= d": "nearest_ties_up",
    "2 * r > d": "nearest_ties_down",
    "greater | (equal & parity)": "nearest_ties_even",
    "greater | equal": "nearest_ties_up",
    "`2r>d`, or if `2r=d` and q is odd": "nearest_ties_even",
    "ties-to-even": "nearest_ties_even",
    "round_even": "nearest_ties_even",
    "rne": "nearest_ties_even",
    "ties toward positive infinity": "nearest_ties_up",
}


def _rounding(m: re.Match[str]) -> Value:
    return {"type": "rounding", "mode": _MODES[" ".join(m[1].split())]}


def _interval(stage: str, unit: str = "scaled_16") -> Callable[[re.Match[str]], Value]:
    def value(m: re.Match[str]) -> Value:
        numbers = [int(item) for item in m.groups()]
        if len({tuple(numbers[i : i + 2]) for i in range(0, len(numbers), 2)}) != 1:
            raise ValueError("bounds differ")
        return {"type": "interval", "low": numbers[0], "high": numbers[1], "unit": unit, "stage": stage}

    return value


def _formula(template: str) -> Callable[[re.Match[str]], Value]:
    """``template`` names the shape the pattern recognizes. Constants come from the text."""
    return lambda m: {"type": "formula", "expression": template.format(*m.groups())}


def _parameter(m: re.Match[str]) -> Value:
    return {"type": "parameter", "value": int(m[1]) if re.fullmatch(r"\d{1,15}", m[1]) else m[1]}


def _named(value: str) -> Callable[[re.Match[str]], Value]:
    return lambda _: {"type": "parameter", "value": value}


def _reject(_: re.Match[str]) -> Value:
    return {"type": "overflow", "policy": "reject"}


def _field(_: re.Match[str]) -> Value:
    return {"type": "field_encoding", "field": "bn254_fr", "negative": "modulus_minus_magnitude"}


def _wire(length: int, tag: int, order: int) -> Callable[[re.Match[str]], Value]:
    names = {"le": "little", "be": "big", "<": "little", ">": "big"}
    return lambda m: {
        "type": "serialization", "length": int(m[length]), "tag": m[tag], "byte_order": names[m[order]]
    }


def _check(coverage: str) -> Callable[[re.Match[str]], Value]:
    return lambda _: {"type": "check", "coverage": coverage}


def _rust_test(contract: str, path: str, name: str, coverage: str, *covers: str) -> Rule:
    pattern = rf"^( *)fn {name}\(\) \{{\n.*?^\1\}}$"
    return Rule(contract, name, "test", path, pattern, _check(coverage), "test", covers=covers)


def _python_test(contract: str, path: str, name: str, coverage: str, *covers: str) -> Rule:
    pattern = rf"^    def {name}\(self\).*?(?=\n    def |\n\n\n|\Z)"
    return Rule(contract, name, "test", path, pattern, _check(coverage), "test", covers=covers)


_I = r"(-?\d+)"
_PAIR = rf"\[{_I},\s*{_I}\]"
_STEPS = ("prediction", "gradient", "update", "aggregate")


def _numeric() -> list[Rule]:
    def spec(about: str, pattern: str, value: Callable[[re.Match[str]], Value]) -> Rule:
        return Rule(NUM, about, "json", JSON, pattern, value)

    def row(about: str, label: str, stage: str, unit: str = "scaled_16") -> Rule:
        return Rule(NUM, about, "ledger", PROSE, rf"^\| {re.escape(label)} \| {_PAIR} \|$", _interval(stage, unit))

    def oracle(about: str, pattern: str, value: Callable[[re.Match[str]], Value]) -> Rule:
        return Rule(NUM, about, "oracle", ORACLE, pattern, value, "reference")

    def host(about: str, pattern: str, value: Callable[[re.Match[str]], Value]) -> Rule:
        return Rule(NUM, about, "host", HOST, pattern, value, "implementation")

    def circuit(about: str, pattern: str, value: Callable[[re.Match[str]], Value]) -> Rule:
        return Rule(NUM, about, "circuit", CIRCUIT, pattern, value, "constraint")

    def bound(about: str, variable: str, given: str, stage: str, unit: str = "scaled_16") -> Rule:
        text = rf"bound\(\s*cs(?:\.clone\(\))?,\s*&{variable},\s*{given},\s*{_I},\s*{_I},?\s*\)"
        return circuit(about, text, _interval(stage, unit))

    divide = r"&FpVar::Constant\(field\((\d+)\)\)"
    return [
        spec("rounding", r'"rounding": "([^"]+)"', _rounding),
        spec("scale", r'"scale": (\d+)', lambda m: {"type": "scale", "denominator": int(m[1])}),
        spec("input", rf'"input_integer_range": {_PAIR}', _interval("input")),
        spec("count", rf'"client_count_range": {_PAIR}', _interval("input", "clients_weight")),
        spec("output", rf'"output_integer_range": {_PAIR}', _interval("output")),
        spec("prediction", r'"prediction": "RNE\(w\*x_i/(\d+)\)"', _formula("RNE(w*x_i/{})")),
        spec("gradient", r'"gradient": "RNE\(\(prediction_i-y_i\)\*x_i/(\d+)\)"', _formula("RNE((prediction_i-y_i)*x_i/{})")),
        spec("update", r'"local_update": "w-RNE\(gradient_i/(\d+)\)"', _formula("w-RNE(gradient_i/{})")),
        spec("aggregate", r'"aggregate": "RNE\(sum\(count_i\*local_update_i\)/sum\(count_i\)\)"', _formula("RNE(sum(count_i*update_i)/sum(count_i))")),
        spec("overflow", r'"clipping": "none; reject invalid inputs; no saturation or modular wrap"', _reject),
        spec("wire", r'"input_encoding": "(\d+) bytes; (\w{8}); u16(le|be) ', _wire(1, 2, 3)),
        spec("field", r'"signed_encoding": "[^"]*z>=0 maps to z in Fr, z<0 maps to p-abs\(z\)"', _field),
        spec("field.modulus", r'"field_modulus": "(\d+)"', _parameter),
        spec("field.domain_bytes", r'"field_domain": "first (\d+) bytes of SHA-256 of this exact UTF-8 file interpreted unsigned little-endian"', _parameter),
        Rule(NUM, "rounding", "prose", PROSE, r"increment q if (`2r>d`, or if `2r=d` and q is odd)", _rounding),
        Rule(NUM, "public_input_order", "prose", PROSE, r"Public proof\s+inputs are domain, w, interleaved \(x_i,y_i,count_i\), then output", _named("domain,w,x_i,y_i,count_i,output")),
        row("input", "w,x,y", "input"),
        row("prediction.range", "prediction", "intermediate"),
        row("residual.range", "residual prediction-y", "intermediate"),
        row("gradient.range", "gradient", "intermediate"),
        row("update.range", "local updated weight", "intermediate"),
        row("output", "aggregate", "output"),
        Rule(NUM, "example", "prose", PROSE, r"predictions \[8,-4,12\],\ngradients \[-8,-6,6\], updated weights \[10,10,6\], numerator 36, denominator 4 and\naggregate 9", _named("golden-case-aggregate-9"), standing="example"),
        # Reference
        oracle("rounding", r"(round\(Fraction\(numerator, sum\(counts\)\)\))", _rounding),
        oracle("scale", r'HEADER = b"FZKNUM01" \+ struct\.pack\("<HHI", 1, 3, (\d+)\)', lambda m: {"type": "scale", "denominator": int(m[1])}),
        oracle("input", rf"integer\(w, {_I}, {_I}\).*?integer\(xi, {_I}, {_I}\), integer\(yi, {_I}, {_I}\)", _interval("input")),
        oracle("count", rf"integer\(count, {_I}, {_I}\)", _interval("input", "clients_weight")),
        oracle("prediction", r"round\(Fraction\(w \* xi, (\d+)\)\) for xi in x", _formula("RNE(w*x_i/{})")),
        oracle("gradient", r"round\(Fraction\(\(pi - yi\) \* xi, (\d+)\)\)", _formula("RNE((prediction_i-y_i)*x_i/{})")),
        oracle("update", r"w - round\(Fraction\(gi, (\d+)\)\) for gi in gradients", _formula("w-RNE(gradient_i/{})")),
        oracle("aggregate", r"numerator = sum\(ni \* ui for ni, ui in zip\(counts, updates, strict=True\)\).*?round\(Fraction\(numerator, sum\(counts\)\)\)", _formula("RNE(sum(count_i*update_i)/sum(count_i))")),
        oracle("overflow", r'if type\(value\) is not int or not lower <= value <= upper:\s+raise ValueError\("integer-range"\)', _reject),
        oracle("wire", r'HEADER = b"(\w{8})" \+ struct\.pack\("(<|>)HHI".*?len\(data\) != (\d+)', _wire(3, 1, 2)),
        Rule(NUM, "field.modulus", "golden", GOLDEN, r"^MODULUS = (\d+)$", _parameter, "reference"),
        Rule(NUM, "field", "golden", GOLDEN, r'"field_le_hex": \(n % MODULUS\)\.to_bytes\(32, "little"\)', _field, "reference"),
        # Host
        host("rounding", r"Ok\(q \+ i128::from\(([^\n]+)\)\)$", _rounding),
        host("scale", r'b"FZKNUM01\\x01\\x00\\x03\\x00\\x([0-9a-f]{2})\\x00\\x00\\x00"', lambda m: {"type": "scale", "denominator": int(m[1], 16)}),
        host("input", rf"\.chain\(self\.y\.iter\(\)\)\s+\.any\(\|v\| !\({_I}\.\.={_I}\)\.contains\(v\)\)", _interval("input")),
        host("count", rf"self\.counts\.iter\(\)\.any\(\|v\| !\({_I}\.\.={_I}\)\.contains\(v\)\)", _interval("input", "clients_weight")),
        host("prediction", r"let prediction = round_even\(i128::from\(batch\.w\) \* i128::from\(batch\.x\[i\]\), (\d+)\)", _formula("RNE(w*x_i/{})")),
        host("gradient", r"let gradient = round_even\(\s*\(prediction - i128::from\(batch\.y\[i\]\)\) \* i128::from\(batch\.x\[i\]\),\s*(\d+),?\s*\)", _formula("RNE((prediction_i-y_i)*x_i/{})")),
        host("update", r"let update = i128::from\(batch\.w\) - round_even\(gradient, (\d+)\)", _formula("w-RNE(gradient_i/{})")),
        host("aggregate", r"numerator \+= update \* i128::from\(batch\.counts\[i\]\);\s+denominator \+= i128::from\(batch\.counts\[i\]\);.*?round_even\(numerator, denominator\)", _formula("RNE(sum(count_i*update_i)/sum(count_i))")),
        host("overflow", r'return Err\(ContractError\("input-range"\)\);', _reject),
        host("wire", r'HEADER: \[u8; 16\] = \*b"(\w{8})\\x.*?INPUT_BYTES: usize = (\d+);.*?i64::from_(le|be)_bytes', _wire(2, 1, 3)),
        Rule(NUM, "field.domain_bytes", "circuit", CIRCUIT, r'include_bytes!\("\.\./\.\./\.\./specs/numeric-contract-v1\.json"\)\);\s+Fr::from_le_bytes_mod_order\(&digest\[\.\.(\d+)\]\)', _parameter, "implementation"),
        Rule(NUM, "public_input_order", "circuit", CIRCUIT, r"let mut inputs = vec!\[domain\(\), field\(batch\.w\.into\(\)\)\];\s+for i in 0\.\.3 \{\s+inputs\.extend\(\[\s+field\(batch\.x\[i\]\.into\(\)\),\s+field\(batch\.y\[i\]\.into\(\)\),\s+field\(batch\.counts\[i\]\.into\(\)\),\s+\]\);\s+\}\s+inputs\.push\(field\(output\.into\(\)\)\);", _named("domain,w,x_i,y_i,count_i,output"), "implementation"),
        # Constraints
        circuit("rounding", r"let increment = ([^;]+);", _rounding),
        circuit("input", rf"&w, batch\.w\.into\(\), {_I}, {_I}\).*?&x, xv, {_I}, {_I}\).*?&y, yv, {_I}, {_I}\)", _interval("input")),
        bound("count", "count", "cv", "input", "clients_weight"),
        bound("prediction.range", "prediction", r"witness\.predictions\[i\]\.into\(\)", "intermediate"),
        bound("residual.range", "residual", "residual_value", "intermediate"),
        bound("gradient.range", "gradient", r"witness\.gradients\[i\]\.into\(\)", "intermediate"),
        bound("update.range", "update", r"witness\.updates\[i\]\.into\(\)", "intermediate"),
        bound("output", "claimed", r"self\.claimed\.into\(\)", "output"),
        circuit("prediction", rf"&\(&w \* &x\),\s*i128::from\(batch\.w\) \* xv,\s*{divide}", _formula("RNE(w*x_i/{})")),
        circuit("gradient", rf"let residual = prediction - y;.*?&\(residual \* x\),\s*residual_value \* xv,\s*{divide}", _formula("RNE((prediction_i-y_i)*x_i/{})")),
        circuit("update", rf"let update = &w\s*- rounded\(\s*cs\.clone\(\),\s*&gradient,\s*witness\.gradients\[i\]\.into\(\),\s*{divide}", _formula("w-RNE(gradient_i/{})")),
        circuit("aggregate", r"numerator \+= update \* &count;\s+denominator \+= count;.*?rounded\(\s*cs\.clone\(\),\s*&numerator,\s*num_value,\s*&denominator,", _formula("RNE(sum(count_i*update_i)/sum(count_i))")),
        circuit("field", r"if v >= 0 \{\s*Fr::from\(v as u128\)\s*\} else \{\s*-Fr::from\(v\.unsigned_abs\(\)\)\s*\}", _field),
        # Tests
        _rust_test(NUM, VECTORS, "shared_exact_vectors_match_the_independent_oracle", "sampled", *_STEPS, "rounding", "scale", "wire", "output"),
        _rust_test(NUM, VECTORS, "shared_invalid_vectors_are_refused", "sampled", "overflow", "wire"),
        _rust_test(NUM, VECTORS, "byte_level_entry_paths_are_refused", "sampled", "input", "count", "overflow", "wire"),
        _rust_test(NUM, DOMAIN, "host_equals_the_oracle_on_every_local_update_and_aggregate", "exhaustive", *_STEPS, "rounding"),
        _rust_test(NUM, DOMAIN, "circuit_accepts_the_oracle_result_for_every_reachable_rounding", "sampled", *_STEPS, "rounding"),
        _rust_test(NUM, CIRCUIT, "domain_public_input_is_the_contract_tag", "sampled", "field.domain_bytes"),
        _rust_test(NUM, CIRCUIT, "public_inputs_use_signed_residue_embedding", "sampled", "field", "public_input_order"),
        _rust_test(NUM, CIRCUIT, "contract_field_modulus_and_no_wrap_margin", "sampled", "field.modulus"),
        _rust_test(NUM, CIRCUIT, "range_ledger_extremes_and_one_past_bounds", "sampled", "gradient.range", "update.range"),
        _python_test(NUM, DOMAIN_PY, "test_reached_values_stay_inside_the_published_ledger", "exhaustive", "prediction.range", "gradient.range", "update.range"),
        _python_test(NUM, DOMAIN_PY, "test_rounding_constraints_admit_exactly_one_result", "exhaustive", "rounding"),
        Rule(NUM, "no_wrap_argument", "prose", PROSE, r"The largest quotient product is.*?not a cryptographic soundness proof\.", lambda _: {"type": "assumption", "statement": "Prose argument that bounded field equalities are integer equalities."}),
    ]


def _private() -> list[Rule]:
    rules = [
        Rule(PRIV, "public_field_count", "json", PRIVATE_JSON, r'"public_field_count": (\d+)', _parameter),
        Rule(PRIV, "numeric_contract", "json", PRIVATE_JSON, r'"numeric_contract": "([^"]+)"', _parameter),
        _python_test(PRIV, "tests/test_private_transcript.py", "test_public_vectors_and_exact_lengths", "sampled", "context_bytes", "statement_bytes"),
        _python_test(PRIV, "tests/test_private_transcript.py", "test_domain_and_opening_substitution_changes_commitment", "sampled", "model_commitment.tag", "data_commitment.tag"),
        Rule(PRIV, "hiding_assumption", "json", PRIVATE_JSON, r'"hiding_assumption": "([^"]+)"', lambda m: {"type": "assumption", "statement": m[1]}),
        Rule(PRIV, "binding_assumption", "json", PRIVATE_JSON, r'"binding_assumption": "([^"]+)"', lambda m: {"type": "assumption", "statement": m[1]}),
    ]
    for name in ("context", "statement", "envelope"):
        rules += [
            Rule(PRIV, f"{name}_bytes", "json", PRIVATE_JSON, rf'"{name}_bytes": (\d+)', _parameter),
            Rule(PRIV, f"{name}_bytes", "host", PRIVATE, rf"pub const {name.upper()}_BYTES: usize = (\d+);", _parameter, "implementation"),
        ]
    for name, call in (("model", r"model = commitment\("), ("data", r"data_root = commitment\(")):
        rules += [
            Rule(PRIV, f"{name}_commitment.tag", "json", PRIVATE_JSON, rf'"{name}_commitment": "SHA256\((\w{{8}}) \|\|', _parameter),
            Rule(PRIV, f"{name}_commitment.tag", "host", PRIVATE, rf'pub const {name.upper()}_DOMAIN: &\[u8; 8\] = b"(\w{{8}})";', _parameter, "implementation"),
            Rule(PRIV, f"{name}_commitment.tag", "oracle", TRANSCRIPT, rf'{call}b"(\w{{8}})"', _parameter, "reference"),
        ]
    return rules


def _privacy() -> list[Rule]:
    base = "specs/privacy/"
    rules = [
        Rule(SENS, "sensitivity.weighted_sum", "json", base + "sensitivity-pilot-a1-v1.json", r'"max_weighted_sum_sensitivity": \{[^}]*?"weighted_sum": (\d+)', _parameter),
        Rule(SENS, "adjacency", "json", base + "sensitivity-pilot-a1-v1.json", r'"supported": "([a-z-]+)"', _parameter),
        Rule(SENS, "adjacency", "oracle", SENSITIVITY, r'^ADJACENCY = "([a-z-]+)"', _parameter, "reference"),
    ]
    # Three later records reuse the sensitivity. If one drifts, that is a contradiction.
    for name in ("mechanism", "entropy", "accounting"):
        rules.append(Rule(SENS, "sensitivity.weighted_sum", name, f"{base}{name}-pilot-a1-v1.json", r'"sensitivity_used": (\d+)', _parameter))
    return rules


def _aggregation() -> list[Rule]:
    def spec(about: str, pattern: str, value: Callable[[re.Match[str]], Value]) -> Rule:
        return Rule(AGG, about, "json", AGGREGATION, pattern, value)

    def place(role: str, name: str, about: str, path: str, pattern: str, value: Callable[[re.Match[str]], Value] = _parameter) -> Rule:
        return Rule(AGG, about, name, path, pattern, value, role)

    def oracle(about: str, path: str, pattern: str, value: Callable[[re.Match[str]], Value] = _parameter) -> Rule:
        return place("reference", "oracle", about, path, pattern, value)

    def host(about: str, file: str, pattern: str, value: Callable[[re.Match[str]], Value] = _parameter) -> Rule:
        return place("implementation", "host", about, SECURE + file, pattern, value)

    def circuit(about: str, pattern: str, value: Callable[[re.Match[str]], Value] = _parameter) -> Rule:
        return place("constraint", "circuit", about, SECURE + "crypto.rs", pattern, value)

    def assumed(about: str, key: str) -> Rule:
        return spec(about, rf'"{key}": "([^"]+)"', lambda m: {"type": "assumption", "statement": m[1]})

    parent = _interval("input")
    return [
        spec("aggregate.rounding", r"subtract \d+\*denominator, then (ties-to-even) division", _rounding),
        oracle("aggregate.rounding", SENSITIVITY, r"total = encoded - \d+ \* denominator\s+return total, denominator, (rne)\(total, denominator\)", _rounding),
        # Core's `round_even` is itself the subject of the fzknum rounding rule.
        host("aggregate.rounding", "durable.rs", r"i64::try_from\((round_even)\(sum\.into\(\), denominator\.into\(\)\)\?\)", _rounding),
        spec("update.offset", r"u=local_update\+(\d+) in", _parameter),
        oracle("update.offset", SENSITIVITY, r"total = encoded - (\d+) \* denominator"),
        host("update.offset", "durable.rs", r"^\s+- (\d+) \* i64::from\(denominator\);"),
        circuit("update.offset", r"&\(&update \+ field\((\d+)\)\)"),
        spec("parent", rf"a child whose model is outside {_PAIR} is never released", parent),
        oracle("parent", STATE, rf"^PARENT_RANGE = \({_I}, {_I}\)$", parent),
        host("parent", "mod.rs", rf"pub const PARENT_RANGE: \(i64, i64\) = \({_I}, {_I}\);", parent),
        circuit("parent", rf"bound\(cs\.clone\(\), &w, self\.w\.into\(\), {_I}, {_I}\)", parent),
        spec("sequence.max", r"version 2, sequence <= (\d+),", _parameter),
        oracle("sequence.max", STATE, r'0 <= value\["sequence"\] <= (\d+)'),
        host("sequence.max", "mod.rs", r"self\.sequence <= (\d+)"),
        spec("state.tag", r"State v2, hash domain ([a-z0-9-]+):", _parameter),
        oracle("state.tag", STATE, r'return rust_hash\("(complete-state-[^"]+)", value\)'),
        host("state.tag", "mod.rs", r'hash\("(complete-state-[^"]+)", self\)'),
        spec("context.tag", r"Context v2, hash domain ([a-z0-9-]+):", _parameter),
        oracle("context.tag", STATE, r'return rust_hash\("(aggregation-context-[^"]+)", ordered\)'),
        host("context.tag", "mod.rs", r'hash\("(aggregation-context-[^"]+)", self\)'),
        spec("relation.tag", r'"relation_id": "SHA-256\(([a-z0-9-]+) \|\|', _parameter),
        host("relation.tag", "crypto.rs", r'hash\(\s*"([^"]+)",\s*&include_str!\("(?:\.\./){4}specs/aggregation-v2\.json"\)'),
        spec("key_epoch.first", r"v2 key epochs start at (\d+);", _parameter),
        host("key_epoch.first", "mod.rs", r"pub const FIRST_V2_KEY_EPOCH: u32 = (\d+);"),
        spec("context_scalar.bytes", r"first (\d+) bytes of the aggregation-context-v2", _parameter),
        host("context_scalar.bytes", "crypto.rs", r"CircuitField::from_le_bytes_mod_order\(&context\.id\(\)\?\[\.\.(\d+)\]\)"),
        spec("generator.tag", r"SHA-256 domain (\S+) plus u32le counter", _parameter),
        host("generator.tag", "crypto.rs", r'hash\.update\(b"(FZKML/Pedersen[^"]+)"\)'),
        spec("data.packing", r"D=\(x\+(\d+)\+(\d+)\*\(y\+(\d+)\)\)\*G", _formula("x+{}+{}*(y+{})")),
        host("data.packing", "crypto.rs", r"let packed = \(witness\.x \+ (\d+)\) \+ (\d+) \* \(witness\.y \+ (\d+)\)", _formula("x+{}+{}*(y+{})")),
        circuit("data.packing", r"&\(x \+ field\((\d+)\) \+ \(y \+ field\((\d+)\)\) \* field\((\d+)\)\)", _formula("x+{0}+{2}*(y+{1})")),
        spec("numeric_contract", r'"numeric_relation": "(\S+) local step', _parameter),
        assumed("corruption_assumption", "corruption"),
        assumed("generator_assumption", "h_derivation"),
        _rust_test(AGG, SECURE + "durable_tests.rs", "decode_sum_rejects_out_of_range_and_wrapped_aggregate", "sampled", "update.offset", "aggregate.rounding"),
        _rust_test(AGG, SECURE + "durable_tests.rs", "decode_sum_table_is_the_one_the_sensitivity_bound_uses", "exhaustive", "update.offset", "aggregate.rounding"),
        _rust_test(AGG, SECURE + "v2_tests.rs", "released_model_outside_next_parent_range_follows_v2_rule", "sampled", "parent"),
        _rust_test(AGG, SECURE + "v2_tests.rs", "context_v2_id_roundtrip", "sampled", "state.tag", "context.tag", "relation.tag"),
        _rust_test(AGG, SECURE + "v2_tests.rs", "profile_check_binds_v2_profile_relation_and_key_epoch", "sampled", "key_epoch.first"),
        _rust_test(AGG, SECURE + "crypto.rs", "private_relation_rejects_forged_output_and_data", "sampled", "data.packing"),
        _rust_test(AGG, SECURE + "continuation_tests.rs", "skip_successor_is_parent_with_next_sequence", "sampled", "sequence.max"),
        _python_test(AGG, "tests/test_state_v2.py", "test_context_id_matches_rust_vector", "sampled", "context.tag"),
    ]


RULES = (
    *_aggregation(),
    *_numeric(),
    *_private(),
    *_privacy(),
    Rule(M0, "rounding", "prose", "specs/m0/relation-v0.1.md", r"`rnd16\(v\)=floor\(\(v\+8\)/16\)`, (ties toward positive infinity)", _rounding),
)

_RANGES = ("input", "count", "output", "prediction.range", "residual.range", "gradient.range", "update.range")
OBLIGATIONS = (
    Obligation(NUM, "no_wrap", "Every accepted field equality between bounded witnesses is an integer equality.", ("rounding", "field", "field.modulus", *_RANGES), ((f"{NUM}:prose/no_wrap_argument", "argument"), (f"{NUM}:test/contract_field_modulus_and_no_wrap_margin", "sampled_test"))),
    Obligation(NUM, "host_equals_reference", "The Rust evaluator returns the reference result for every valid batch.", (*_STEPS, "rounding", "input", "count"), ((f"{NUM}:test/host_equals_the_oracle_on_every_local_update_and_aggregate", "exhaustive_test"),)),
    Obligation(NUM, "circuit_accepts_honest", "The constraints accept the reference result for every valid batch.", (*_STEPS, "rounding", *_RANGES), ((f"{NUM}:test/circuit_accepts_the_oracle_result_for_every_reachable_rounding", "sampled_test"),)),
    Obligation(NUM, "rounding_unique", "A Python restatement of the rounding constraints admits exactly one result.", ("rounding",), ((f"{NUM}:test/test_rounding_constraints_admit_exactly_one_result", "exhaustive_test"),)),
    Obligation(NUM, "restatement_matches_circuit", "That Python restatement equals the constraints in the Rust source.", ("rounding",)),
    Obligation(NUM, "decoder_canonical", "Every byte string other than a canonical encoding is refused.", ("wire", "input", "count", "overflow"), ((f"{NUM}:test/byte_level_entry_paths_are_refused", "sampled_test"),)),
    Obligation(NUM, "independent_review", "A person independent of the authors has reviewed this contract and its circuit.", ("rounding",)),
    Obligation(PRIV, "commitment_binding", "Accepted commitments open to the values used in the arithmetic.", ("model_commitment.tag", "data_commitment.tag")),
    Obligation(AGG, "aggregate_no_wrap", "A reconstructed sum outside the integer range is refused and never read as a value.", ("update.offset",), ((f"{AGG}:test/decode_sum_rejects_out_of_range_and_wrapped_aggregate", "sampled_test"),)),
    Obligation(AGG, "aggregate_rounding_proved", "A proof covers the division that turns the weighted sum into the released model.", ("aggregate.rounding",)),
    Obligation(AGG, "generator_independence", "Nobody knows the discrete logarithm between the two commitment generators.", ("generator.tag",)),
    Obligation(SENS, "sensitivity_derivation", "The stated sensitivity is the maximum over every public parent and weight vector.", ("sensitivity.weighted_sum", "adjacency")),
)
UNKNOWNS = (
    (AGG, "output_privacy", "The relation lists privacy of the released output under unsupported."),
    (AGG, "setup", "The proving key comes from a local randomized research setup."),
    (NUM, "cryptographic_soundness", "The contract says that its no-wrap argument is not a cryptographic soundness proof."),
    (NUM, "float_training_error", "Quantization and float training error are measurements outside the proved computation."),
    (PRIV, "hiding", "Hiding is conditional on a stated assumption that nobody independent has reviewed."),
    (SENS, "runtime_mechanism", "The privacy records describe a reference calculation. The runtime adds no noise."),
)


def load(source: Source) -> Graph:
    """The numeric, private-transition and pilot sensitivity slice of one Core commit."""
    return build(source, CONTRACTS, RULES, OBLIGATIONS, UNKNOWNS)
