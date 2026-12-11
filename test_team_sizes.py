import json
import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

import logic
import ratings
import ui_components
import voting


CALIBRATION = {
    "season": "Test",
    "sample_matches": 3,
    "eligible_players": 3,
    "goal_reference": 3.5,
    "goal_prior": 1.8,
    "result_prior": 0.5,
    "prior_matches": 5.0,
    "mvp_prior_matches": 5.0,
}


def make_players(count: int) -> pd.DataFrame:
    return pd.DataFrame([
        {
            "id_giocatore": i,
            "nome_completo": f"Giocatore {i:02d}",
            "data_creazione": "2026-01-01",
            "in_gruppo_ristretto": True,
        }
        for i in range(1, count + 1)
    ])


def _app_harness():
    import os
    import sys
    import pandas as pd
    import streamlit as st
    from unittest.mock import patch as _patch

    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())

    import app as calcetto_app
    import storage
    import voting as voting_mod

    players = st.session_state.setdefault(
        "test_players",
        pd.DataFrame([
            {
                "id_giocatore": i,
                "nome_completo": f"Player {i:02d}",
                "data_creazione": "2026-01-01",
                "in_gruppo_ristretto": True,
            }
            for i in range(1, 15)
        ]),
    )
    matches = st.session_state.setdefault(
        "test_matches",
        pd.DataFrame([
            {
                "id_partita": 1,
                "data": "2026-10-01",
                "squadra_a_giocatori": ", ".join(f"Player {i:02d}" for i in range(1, 7)),
                "squadra_b_giocatori": ", ".join(f"Player {i:02d}" for i in range(7, 13)),
                "gol_squadra_a": 4,
                "gol_squadra_b": 2,
                "esito": "Vittoria Squadra A",
                "marcatori": '{"Player 01": 4, "Player 07": 2}',
            }
        ]),
    )

    def fake_save_partite(df):
        st.session_state["test_matches"] = df.copy()
        return True

    def fake_update_partita(match_id, payload):
        df = st.session_state["test_matches"].copy()
        idx = df[df["id_partita"] == match_id].index
        for k, v in payload.items():
            df.loc[idx, k] = v
        st.session_state["test_matches"] = df
        return True

    page = st.session_state.get("test_page", "generator")
    with _patch.object(storage, "save_partite", fake_save_partite), \
         _patch.object(storage, "update_partita", fake_update_partita), \
         _patch.object(voting_mod, "next_identifier", lambda df, col, field: int(df[col].max()) + 1 if not df.empty else 1):
        if page == "generator":
            calcetto_app.view_generatore_squadre(players, matches, is_admin=True, df_voti=pd.DataFrame())
        elif page == "add":
            calcetto_app.view_add_match(players, matches, is_admin=True)
        elif page == "history":
            calcetto_app.view_match_history(players, matches, is_admin=True, df_voti=pd.DataFrame())


class VariableTeamSizeLogicTests(unittest.TestCase):
    def test_balance_teams_across_formats(self):
        for n in [4, 5, 6, 7, 8, 11]:
            with self.subTest(team_size=n):
                names = [f"P{i:02d}" for i in range(1, 2 * n + 1)]
                elos = {name: 1400.0 + (idx * 25.0) for idx, name in enumerate(names)}
                res = logic.balance_teams(names, elos, team_size=n)
                self.assertNotIn("error", res)
                self.assertEqual(res["team_size"], n)
                self.assertEqual(len(res["team_a"]), n)
                self.assertEqual(len(res["team_b"]), n)
                self.assertEqual(set(res["team_a"]) | set(res["team_b"]), set(names))
                self.assertEqual(set(res["team_a"]) & set(res["team_b"]), set())
                self.assertLessEqual(res["diff_elo"], 25.0)

    def test_balance_teams_rejects_invalid_counts_and_duplicates(self):
        elos = {}
        odd = logic.balance_teams(["A", "B", "C"], elos)
        self.assertIn("error", odd)

        mismatch = logic.balance_teams([f"P{i}" for i in range(10)], elos, team_size=6)
        self.assertIn("error", mismatch)

        dupes = logic.balance_teams(["A", "A", "B", "C"], elos, team_size=2)
        self.assertIn("error", dupes)

    def test_mixed_5v5_and_6v6_and_7v7_statistics_and_voting(self):
        players = make_players(14)
        names = players["nome_completo"].tolist()
        matches = pd.DataFrame([
            {
                "id_partita": 1,
                "data": "2026-10-01",
                "squadra_a_giocatori": ", ".join(names[:5]),
                "squadra_b_giocatori": ", ".join(names[5:10]),
                "gol_squadra_a": 5,
                "gol_squadra_b": 3,
                "esito": "Vittoria Squadra A",
                "marcatori": json.dumps({names[0]: 3, names[1]: 2, names[5]: 3}),
            },
            {
                "id_partita": 2,
                "data": "2026-10-08",
                "squadra_a_giocatori": ", ".join(names[:6]),
                "squadra_b_giocatori": ", ".join(names[6:12]),
                "gol_squadra_a": 4,
                "gol_squadra_b": 4,
                "esito": "Pareggio",
                "marcatori": json.dumps({names[5]: 4, names[11]: 4}),
            },
            {
                "id_partita": 3,
                "data": "2026-10-15",
                "squadra_a_giocatori": ", ".join(names[:7]),
                "squadra_b_giocatori": ", ".join(names[7:14]),
                "gol_squadra_a": 2,
                "gol_squadra_b": 6,
                "esito": "Vittoria Squadra B",
                "marcatori": json.dumps({names[0]: 2, names[13]: 6}),
            },
        ])

        elos, _ = logic.calculate_elo_ratings(players, matches)
        self.assertEqual(len(elos), 14)

        board = logic.calculate_leaderboard(players, matches, elos).set_index("Giocatore")
        self.assertEqual(board.loc[names[0], "PG"], 3)
        self.assertEqual(board.loc[names[11], "PG"], 2)
        self.assertEqual(board.loc[names[13], "PG"], 1)

        scorers = logic.calculate_scorers(players, matches).set_index("Giocatore")
        self.assertEqual(scorers.loc[names[13], "Gol Totali"], 6)

        ctx = ratings.build_context(players, matches, pd.DataFrame(), CALIBRATION)
        stats_p14 = ratings.calculate_player_stats(names[13], players, matches, pd.DataFrame(), elos, rating_context=ctx)
        self.assertEqual(stats_p14["pg"], 1)
        self.assertIsNotNone(stats_p14["ovr"])

        self.assertEqual(len(voting.participants(matches.iloc[1])), 12)
        self.assertEqual(len(voting.participants(matches.iloc[2])), 14)


class VariableTeamSizeComponentTests(unittest.TestCase):
    def test_pitch_renders_all_players_for_6v6_and_8v8(self):
        for n in [5, 6, 8]:
            with self.subTest(team_size=n):
                team_a = [f"Alpha_{i}" for i in range(1, n + 1)]
                team_b = [f"Beta_{i}" for i in range(1, n + 1)]
                ovrs = {p: 70 + idx for idx, p in enumerate(team_a + team_b)}
                with patch.object(ui_components, "render_html") as render:
                    ui_components.render_tactical_pitch(team_a, team_b, {}, player_ovrs=ovrs)
                html = render.call_args.args[0]
                for p in team_a + team_b:
                    self.assertIn(p, html)

    def test_scoreboard_displays_format_badge(self):
        match_6v6 = pd.Series({
            "id_partita": 9,
            "data": "2026-11-01",
            "gol_squadra_a": 6,
            "gol_squadra_b": 5,
            "esito": "Vittoria Squadra A",
            "squadra_a_giocatori": "A1, A2, A3, A4, A5, A6",
            "squadra_b_giocatori": "B1, B2, B3, B4, B5, B6",
            "marcatori": "{}",
        })
        with patch.object(ui_components, "render_html") as render:
            ui_components.render_champions_scoreboard(match_6v6)
        html = render.call_args.args[0]
        self.assertIn("6 VS 6", html)


class VariableTeamSizeUITests(unittest.TestCase):
    def test_generator_6v6_and_downsize_to_5v5_without_error(self):
        at = AppTest.from_function(_app_harness, default_timeout=20)
        at.session_state["test_page"] = "generator"
        at.run()
        self.assertFalse(at.exception)

        # Seleziona formato 6 vs 6 (12 giocatori)
        at.selectbox(key="generator_team_size_select").select(6).run()
        self.assertFalse(at.exception)

        chosen_12 = [f"Player {i:02d}" for i in range(1, 13)]
        at.multiselect(key="generator_ten_select").set_value(chosen_12).run()
        self.assertFalse(at.exception)

        # Genera formazioni 6 vs 6
        next(b for b in at.button if "Genera Formazioni" in b.label).click().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.session_state["last_balanced"]["team_a"]), 6)
        self.assertEqual(len(at.session_state["last_balanced"]["team_b"]), 6)

        # Riduci il formato da 6 vs 6 a 5 vs 5 con 12 giocatori selezionati: nessuna eccezione Streamlit
        at.selectbox(key="generator_team_size_select").select(5).run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.multiselect(key="generator_ten_select").value), 10)

    def test_add_match_6v6_prefill_and_save(self):
        at = AppTest.from_function(_app_harness, default_timeout=20)
        at.session_state["test_page"] = "add"
        at.session_state["prefill_team_size"] = 6
        at.session_state["prefill_team_a"] = [f"Player {i:02d}" for i in range(1, 7)]
        at.session_state["prefill_team_b"] = [f"Player {i:02d}" for i in range(7, 13)]
        at.run()
        self.assertFalse(at.exception)
        self.assertEqual(at.selectbox(key="add_match_team_size").value, 6)
        self.assertEqual(len(at.multiselect(key="multiselect_sq_a").value), 6)
        self.assertEqual(len(at.multiselect(key="multiselect_sq_b").value), 6)

        # Registra gara 0-0 in 6 vs 6
        next(b for b in at.button if "Salva Partita" in b.label).click().run()
        self.assertFalse(at.exception)
        saved = at.session_state["test_matches"]
        self.assertEqual(len(saved), 2)
        last = saved.iloc[-1]
        self.assertEqual(len(last["squadra_a_giocatori"].split(",")), 6)
        self.assertEqual(len(last["squadra_b_giocatori"].split(",")), 6)

    def test_history_edit_detects_existing_6v6_match(self):
        at = AppTest.from_function(_app_harness, default_timeout=20)
        at.session_state["test_page"] = "history"
        at.run()
        self.assertFalse(at.exception)
        self.assertEqual(at.selectbox(key="edit_team_size_1").value, 6)
        self.assertEqual(len(at.multiselect(key="edit_sq_a_1").value), 6)
        self.assertEqual(len(at.multiselect(key="edit_sq_b_1").value), 6)


if __name__ == "__main__":
    unittest.main()
