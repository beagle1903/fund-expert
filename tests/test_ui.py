from fundexpert.ui import load_last_run_state, save_last_run_state

def test_load_save_last_run_state(tmp_path, monkeypatch):
    test_file = tmp_path / "last.json"
    import fundexpert.ui
    monkeypatch.setattr(fundexpert.ui, "LAST_RUN_FILE", test_file)
    
    # test empty
    assert load_last_run_state() == {}
    
    # test save
    state = {"universe": "tefas", "risk_level": "low"}
    save_last_run_state(state)
    assert load_last_run_state() == state
    
    # test invalid json
    test_file.write_text("{invalid")
    assert load_last_run_state() == {}

    # test OS error during save
    from unittest.mock import patch
    with patch("os.replace", side_effect=OSError):
        save_last_run_state(state)


def test_risk_prompt_names_each_limit_and_accepts_the_saved_level():
    import questionary
    from questionary.prompts.common import InquirerControl

    from fundexpert.ui import PRIORITY_CHOICES, risk_choice_title

    titles = [risk_choice_title(level) for level in PRIORITY_CHOICES]
    assert titles == [
        "low (en fazla risk 3)",
        "medium (en fazla risk 5)",
        "high (sınır yok)",
    ]
    choices = [
        questionary.Choice(title, value=level)
        for title, level in zip(titles, PRIORITY_CHOICES, strict=True)
    ]
    # A saved "low" must still preselect its choice, although the title differs.
    control = InquirerControl(choices, initial_choice="low")
    assert control.get_pointed_at().value == "low"
