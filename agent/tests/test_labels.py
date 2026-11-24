from anvil_agent.labels import label


def test_labels_are_plain() -> None:
    assert label("study_solve", {"id": "heat", "overrides": {"t": "1 mm"}}) == \
        "Solving heat (what-if)"
    assert label("study_put", {"study": {"id": "b"}}) == "Writing the study b"
    assert label("region_set", {"name": "bracket.wall"}) == "Naming a face: bracket.wall"
    assert label("WebFetch", {"url": "https://www.example.org/x"}) == "Reading www.example.org"
    assert label("feature_add", {}) == "Feature add"
    assert "{" not in label("materials_get", {"id": "x"})
