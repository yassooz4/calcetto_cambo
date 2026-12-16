import json
import unittest

import pandas as pd
from streamlit.testing.v1 import AppTest

import logic


def _build_demo_archive(num_matches: int = 8):
    players = pd.DataFrame([
        {"id_giocatore": i, "nome_completo": f"Player {i:02d}", "data_creazione": "2026-01-01", "in_gruppo_ristretto": i <= 8}
        for i in range(1, 11)
    ])
    names = players["nome_completo"].tolist()
    team_a = ", ".join(names[:5])
    team_b = ", ".join(names[5:10])
    matches = []
    for m_id in range(1, num_matches + 1):
        # Squadra A domina le ultime gare, Squadra B perde
        ga, gb = (6, 2) if m_id >= 3 else (3, 3)
        matches.append({
            "id_partita": m_id,
            "data": f"2026-10-{m_id:02d}",
            "squadra_a_giocatori": team_a,
            "squadra_b_giocatori": team_b,
            "gol_squadra_a": ga,
            "gol_squadra_b": gb,
            "esito": "Vittoria Squadra A" if ga > gb else "Pareggio",
            "marcatori": json.dumps({"Player 01": 4, "Player 02": 2, "Player 06": 2}) if ga > gb else "{}",
        })
    return players, pd.DataFrame(matches)


def _form_ui_harness():
    import os
    import sys
    import json as _json
    import pandas as pd
    import streamlit as st
    from unittest.mock import patch as _patch

    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())

    import app as calcetto_app
    import storage
    import voting as voting_mod

    players = pd.DataFrame([
        {"id_giocatore": i, "nome_completo": f"Player {i:02d}", "data_creazione": "2026-01-01", "in_gruppo_ristretto": i <= 6}
        for i in range(1, 11)
    ])
    names = players["nome_completo"].tolist()
    matches = pd.DataFrame([
        {
            "id_partita": m_id,
            "data": f"2026-10-{m_id:02d}",
            "squadra_a_giocatori": ", ".join(names[:5]),
            "squadra_b_giocatori": ", ".join(names[5:10]),
            "gol_squadra_a": 5 if m_id % 2 == 1 else 2,
            "gol_squadra_b": 2 if m_id % 2 == 1 else 4,
            "esito": "Vittoria Squadra A" if m_id % 2 == 1 else "Vittoria Squadra B",
            "marcatori": _json.dumps({"Player 01": 3, "Player 02": 2, "Player 06": 2}),
        }
        for m_id in range(1, 7)
    ])

    st.session_state["authenticated"] = True
    st.session_state["user_role"] = "admin"

    mode = st.session_state.get("harness_mode", "form_view")
    if mode == "full_main":
        with _patch.object(voting_mod, "is_private_admin", lambda: True), \
             _patch.object(storage, "load_data", lambda: (players, matches, pd.DataFrame(), pd.DataFrame(), "Google Sheets (Cloud)", None)):
            calcetto_app.main()
    elif mode == "dashboard":
        calcetto_app.view_dashboard(players, matches, pd.DataFrame(), "Google Sheets (Cloud)")
    elif mode == "cerchia":
        calcetto_app.view_gruppo_ristretto(players, matches, pd.DataFrame(), "Google Sheets (Cloud)", True)
    elif mode == "empty":
        calcetto_app.view_stati_di_forma(players, pd.DataFrame(), "Locale (CSV)")
    else:
        calcetto_app.view_stati_di_forma(players, matches, "Google Sheets (Cloud)")


class FormAnalysisLogicTests(unittest.TestCase):
    def test_window_options_match_requested_filters(self):
        self.assertEqual(logic.FORM_WINDOW_OPTIONS, [3, 5, 10, 15, 20, 25, None])

    def test_on_fire_vs_crisis_detection_and_streaks(self):
        players, matches = _build_demo_archive(num_matches=8)
        for window in logic.FORM_WINDOW_OPTIONS:
            with self.subTest(window=window):
                res = logic.calculate_form_analysis(players, matches, window=window)
                table = res["table"].set_index("Giocatore")
                expected_pg = 8 if window is None else min(8, window)
                self.assertEqual(int(table.loc["Player 01", "PG Periodo"]), expected_pg)
                self.assertGreater(table.loc["Player 01", "Indice Forma"], 75.0)
                self.assertLess(table.loc["Player 06", "Indice Forma"], 30.0)
                self.assertEqual(table.loc["Player 01", "StatoCode"], "on_fire")
                self.assertEqual(table.loc["Player 06", "StatoCode"], "crisis")
                self.assertEqual(table.loc["Player 01", "Serie Vittorie"], 6)
                self.assertEqual(table.loc["Player 06", "Serie Sconfitte"], 6)
                self.assertEqual(len(res["top_on_fire"]), 3)
                self.assertEqual(len(res["top_cold"]), 3)
                # Nessuna sovrapposizione tra Top 3 On Fire e Top 3 Sotto Tono
                hot_set = {r["Giocatore"] for r in res["top_on_fire"]}
                cold_set = {r["Giocatore"] for r in res["top_cold"]}
                self.assertEqual(hot_set & cold_set, set())

    def test_recency_weighting_favors_improving_player_over_declining_player(self):
        players = pd.DataFrame([
            {"id_giocatore": 1, "nome_completo": "InSalita", "in_gruppo_ristretto": True},
            {"id_giocatore": 2, "nome_completo": "InCalo", "in_gruppo_ristretto": True},
        ])
        # 4 gare: prime 2 vinte da InCalo, ultime 2 vinte da InSalita (stesso bilancio 2V-2S e stessi gol)
        matches = pd.DataFrame([
            {"id_partita": 1, "data": "2026-10-01", "squadra_a_giocatori": "InCalo", "squadra_b_giocatori": "InSalita", "gol_squadra_a": 4, "gol_squadra_b": 2, "marcatori": "{}"},
            {"id_partita": 2, "data": "2026-10-02", "squadra_a_giocatori": "InCalo", "squadra_b_giocatori": "InSalita", "gol_squadra_a": 4, "gol_squadra_b": 2, "marcatori": "{}"},
            {"id_partita": 3, "data": "2026-10-03", "squadra_a_giocatori": "InSalita", "squadra_b_giocatori": "InCalo", "gol_squadra_a": 4, "gol_squadra_b": 2, "marcatori": "{}"},
            {"id_partita": 4, "data": "2026-10-04", "squadra_a_giocatori": "InSalita", "squadra_b_giocatori": "InCalo", "gol_squadra_a": 4, "gol_squadra_b": 2, "marcatori": "{}"},
        ])
        res = logic.calculate_form_analysis(players, matches, window=5)
        table = res["table"].set_index("Giocatore")
        self.assertEqual(table.loc["InSalita", "Punti Periodo"], table.loc["InCalo", "Punti Periodo"])
        self.assertGreater(table.loc["InSalita", "Indice Forma"], table.loc["InCalo", "Indice Forma"])

    def test_global_window_marks_absent_players_and_breaks_stale_streaks(self):
        players = pd.DataFrame([
            {"id_giocatore": i, "nome_completo": name, "in_gruppo_ristretto": True}
            for i, name in enumerate(["SemprePresente", "VecchioBomber", "Rimpiazzo", "Avv1", "Avv2"], start=1)
        ])
        matches = []
        # Gare 1..3: VecchioBomber gioca e vince tutte e 3
        for m_id in range(1, 4):
            matches.append({
                "id_partita": m_id,
                "data": f"2026-10-{m_id:02d}",
                "squadra_a_giocatori": "SemprePresente, VecchioBomber",
                "squadra_b_giocatori": "Avv1, Avv2",
                "gol_squadra_a": 5,
                "gol_squadra_b": 2,
                "marcatori": "{}",
            })
        # Gare 4..8 (ultime 5 gare globali): VecchioBomber assente, Rimpiazzo entra e vince
        for m_id in range(4, 9):
            matches.append({
                "id_partita": m_id,
                "data": f"2026-10-{m_id:02d}",
                "squadra_a_giocatori": "SemprePresente, Rimpiazzo",
                "squadra_b_giocatori": "Avv1, Avv2",
                "gol_squadra_a": 5,
                "gol_squadra_b": 2,
                "marcatori": "{}",
            })
        df_matches = pd.DataFrame(matches)

        res = logic.calculate_form_analysis(players, df_matches, window=5)
        table = res["table"].set_index("Giocatore")

        # VecchioBomber non ha giocato nelle ultime 5 gare globali -> Assente, 0/5, striscia aperta interrotta
        self.assertEqual(int(table.loc["VecchioBomber", "PG Periodo"]), 0)
        self.assertEqual(table.loc["VecchioBomber", "Presenze"], "0/5")
        self.assertEqual(table.loc["VecchioBomber", "StatoCode"], "absent")
        self.assertEqual(table.loc["VecchioBomber", "Esiti Lista"], ["—", "—", "—", "—", "—"])
        self.assertEqual(int(table.loc["VecchioBomber", "Serie Vittorie"]), 0)
        self.assertEqual(res["table"].iloc[-1]["Giocatore"], "VecchioBomber")
        self.assertNotIn("VecchioBomber", {r["Giocatore"] for r in res["top_on_fire"]})
        self.assertNotIn("VecchioBomber", {r["Giocatore"] for r in res["top_cold"]})

        # Timeline ELO allineata alle 5 gare globali (+ punto base = 6 punti) per tutti
        for p_name in ["SemprePresente", "VecchioBomber", "Rimpiazzo"]:
            self.assertEqual(len(res["elo_history"][p_name]), 6)

    def test_partial_attendance_is_shrunk_below_full_attendance_winner(self):
        players = pd.DataFrame([
            {"id_giocatore": i, "nome_completo": name, "in_gruppo_ristretto": True}
            for i, name in enumerate(["CinqueSuCinque", "UnoSuCinque", "Sub", "Avv1", "Avv2"], start=1)
        ])
        matches = []
        for m_id in range(1, 6):
            partner = "UnoSuCinque" if m_id == 1 else "Sub"
            matches.append({
                "id_partita": m_id,
                "data": f"2026-10-{m_id:02d}",
                "squadra_a_giocatori": f"CinqueSuCinque, {partner}",
                "squadra_b_giocatori": "Avv1, Avv2",
                "gol_squadra_a": 5,
                "gol_squadra_b": 2,
                "marcatori": "{}",
            })
        res = logic.calculate_form_analysis(players, pd.DataFrame(matches), window=5)
        table = res["table"].set_index("Giocatore")
        self.assertEqual(table.loc["CinqueSuCinque", "Presenze"], "5/5")
        self.assertEqual(table.loc["UnoSuCinque", "Presenze"], "1/5")
        self.assertGreater(table.loc["CinqueSuCinque", "Indice Forma"], table.loc["UnoSuCinque", "Indice Forma"])


class LeaderboardWindowAndPPGTests(unittest.TestCase):
    def test_leaderboard_computes_media_punti_and_global_window_filter(self):
        players = pd.DataFrame([
            {"id_giocatore": 1, "nome_completo": "Alpha", "in_gruppo_ristretto": True},
            {"id_giocatore": 2, "nome_completo": "Beta", "in_gruppo_ristretto": True},
            {"id_giocatore": 3, "nome_completo": "Gamma", "in_gruppo_ristretto": False},
        ])
        # Prime 3 gare vinte da Alpha, ultime 5 gare globali vinte da Beta (con Gamma assente nelle ultime 2)
        matches = []
        for m_id in range(1, 4):
            matches.append({
                "id_partita": m_id,
                "data": f"2026-10-{m_id:02d}",
                "squadra_a_giocatori": "Alpha",
                "squadra_b_giocatori": "Beta",
                "gol_squadra_a": 4,
                "gol_squadra_b": 1,
                "marcatori": "{}",
            })
        for m_id in range(4, 9):
            team_a = "Beta, Gamma" if m_id <= 6 else "Beta"
            matches.append({
                "id_partita": m_id,
                "data": f"2026-10-{m_id:02d}",
                "squadra_a_giocatori": team_a,
                "squadra_b_giocatori": "Alpha",
                "gol_squadra_a": 4,
                "gol_squadra_b": 2,
                "marcatori": "{}",
            })
        df_matches = pd.DataFrame(matches)

        full_board = logic.calculate_leaderboard(players, df_matches, window=None).set_index("Giocatore")
        self.assertEqual(int(full_board.loc["Alpha", "Punti"]), 9)
        self.assertEqual(int(full_board.loc["Alpha", "PG"]), 8)
        self.assertAlmostEqual(float(full_board.loc["Alpha", "Media Punti"]), round(9 / 8, 2))
        self.assertEqual(int(full_board.loc["Beta", "Punti"]), 15)
        self.assertAlmostEqual(float(full_board.loc["Beta", "Media Punti"]), round(15 / 8, 2))

        # Sulle ultime 5 gare globali: Beta ha 5V (15 pt, 3.00 PPG), Gamma 3V e 2 assenze (9 pt, 3.00 PPG), Alpha 0 pt
        last5_board = logic.calculate_leaderboard(players, df_matches, window=5).set_index("Giocatore")
        self.assertEqual(int(last5_board.loc["Beta", "Punti"]), 15)
        self.assertAlmostEqual(float(last5_board.loc["Beta", "Media Punti"]), 3.0)
        self.assertEqual(int(last5_board.loc["Alpha", "Punti"]), 0)
        self.assertAlmostEqual(float(last5_board.loc["Alpha", "Media Punti"]), 0.0)
        self.assertEqual(last5_board.loc["Gamma", "Esiti Ultimi 5"], ["V", "V", "V", "—", "—"])

        # Ordinamento per Media Punti: Gamma (3/3 = 3.00 su storico completo) davanti a Beta (15/8 = 1.88)
        by_ppg = logic.calculate_leaderboard(players, df_matches, window=None, sort_by="Media Punti")
        self.assertEqual(by_ppg.iloc[0]["Giocatore"], "Gamma")


class FormStatusUITests(unittest.TestCase):
    def test_sidebar_menu_removes_mvp_and_passwords_and_includes_stati_di_forma(self):
        at = AppTest.from_function(_form_ui_harness, default_timeout=20)
        at.session_state["harness_mode"] = "full_main"
        at.run()
        self.assertFalse(at.exception)
        nav_options = at.sidebar.radio[0].options
        self.assertIn("🔥 Stati di Forma", nav_options)
        self.assertNotIn("👑 MVP & Peggiore", nav_options)
        self.assertNotIn("🔐 Password Giocatori", nav_options)

    def test_stati_di_forma_renders_all_window_filters_and_cerchia_toggle(self):
        at = AppTest.from_function(_form_ui_harness, default_timeout=20)
        at.session_state["harness_mode"] = "form_view"
        at.run()
        self.assertFalse(at.exception)

        win_radio = at.radio(key="form_window_filter_radio")
        self.assertEqual(
            win_radio.options,
            ["Ultime 3", "Ultime 5", "Ultime 10", "Ultime 15", "Ultime 20", "Ultime 25", "Tutti"],
        )

        for opt in [3, 10, 25, None]:
            win_radio.set_value(opt).run()
            self.assertFalse(at.exception)

        # Filtro Solo Cerchia Ristretta
        at.radio(key="form_scope_filter_radio").set_value("⭐ Solo Cerchia Ristretta").run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.dataframe[0].value), 6)

    def test_stati_di_forma_handles_empty_matches_gracefully(self):
        at = AppTest.from_function(_form_ui_harness, default_timeout=20)
        at.session_state["harness_mode"] = "empty"
        at.run()
        self.assertFalse(at.exception)
        self.assertTrue(any("Nessuna partita registrata" in info.value for info in at.info))

    def test_dashboard_and_cerchia_standings_filters_and_sorting_render_cleanly(self):
        for mode, win_key, sort_key in [
            ("dashboard", "dash_leaderboard_window_radio", "dash_leaderboard_sort_sel"),
            ("cerchia", "cerchia_leaderboard_window_radio", "cerchia_leaderboard_sort_sel"),
        ]:
            with self.subTest(mode=mode):
                at = AppTest.from_function(_form_ui_harness, default_timeout=20)
                at.session_state["harness_mode"] = mode
                at.run()
                self.assertFalse(at.exception)
                win_radio = at.radio(key=win_key)
                self.assertEqual(
                    win_radio.options,
                    ["Tutte", "Ultime 5", "Ultime 10", "Ultime 15", "Ultime 20", "Ultime 25"],
                )
                win_radio.set_value(5).run()
                self.assertFalse(at.exception)
                at.selectbox(key=sort_key).set_value("Media Punti").run()
                self.assertFalse(at.exception)


if __name__ == "__main__":
    unittest.main()
