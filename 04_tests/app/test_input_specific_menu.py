"""Input-specific logics in the process menu: created and switched with static TCs."""
from systemdefiner import storage
from systemdefiner.models.config_schema import ProcessLogic, TCConfig


def _study(client, name="IS"):
    client.post("/new", data={"name": name, "start_year": 2020, "end_year": 2030,
                              "elements": "material"})
    return name


def test_new_input_specific_process_gets_static_tcs(client):
    name = _study(client)
    client.post(f"/{name}/processes/new", data={
        "name": "Mill", "logic": "Splitter_InputSpecific", "stock": "No_Stock",
        "tc_config": "Dynamic"})
    p = storage.load_case_study(name).processes[0]
    assert p.logic == ProcessLogic.splitter_input_specific
    assert p.tc_config == TCConfig.static


def test_switching_to_input_specific_forces_static_but_keeps_yaml_dynamic(client):
    name = _study(client)
    client.post(f"/{name}/processes/new", data={
        "name": "Mill", "logic": "Splitter", "stock": "No_Stock", "tc_config": "Dynamic"})
    edit = {"name": "Mill", "stock": "No_Stock", "tc_config": "Dynamic"}
    client.post(f"/{name}/processes/0/edit", data={**edit, "logic": "Transformer_InputSpecific"})
    assert storage.load_case_study(name).processes[0].tc_config == TCConfig.static

    # A process that already is input-specific with dynamic TCs (authored in
    # config.yaml) keeps them when saved from the editor.
    cfg = storage.load_case_study(name)
    cfg.processes[0].tc_config = TCConfig.dynamic
    storage.save_case_study(cfg)
    client.post(f"/{name}/processes/0/edit", data={**edit, "logic": "Transformer_InputSpecific"})
    assert storage.load_case_study(name).processes[0].tc_config == TCConfig.dynamic
