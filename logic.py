"""
================================================================================
LOGIC.PY - Logica computazionale e algoritmi per Calcetto Stats
Modulo puro per calcoli statistici, ELO, bilanciamento squadre, pagelle/MVP
================================================================================
"""

import math
import json
import itertools
from typing import List, Dict, Tuple, Any, Optional
import pandas as pd


# ==============================================================================
# 1. PARSING MARCATORI & UTILITÀ
# ==============================================================================
def parse_marcatori(marcatori_raw: Any) -> Dict[str, int]:
    """
    Esegue il parsing della stringa marcatori (JSON o stringa formattata 'Nome: gol, Nome2: gol').
    Restituisce un dizionario {nome_giocatore: numero_gol}.
    """
    if pd.isna(marcatori_raw) or not marcatori_raw:
        return {}
    
    if isinstance(marcatori_raw, dict):
        return {str(k).strip(): int(v) for k, v in marcatori_raw.items() if int(v) > 0}
        
    raw_str = str(marcatori_raw).strip()
    if not raw_str:
        return {}

    # Prova parsing come JSON
    try:
        data = json.loads(raw_str)
        if isinstance(data, dict):
            return {str(k).strip(): int(v) for k, v in data.items() if int(v) > 0}
    except Exception:
        pass

    # Fallback su stringa 'Nome: Gol, Nome 2: Gol'
    res = {}
    parts = raw_str.split(",")
    for p in parts:
        if ":" in p:
            chunks = p.split(":")
            nome = chunks[0].strip()
            try:
                gol = int(chunks[1].strip())
                if gol > 0 and nome:
                    res[nome] = res.get(nome, 0) + gol
            except ValueError:
                continue
    return res


def has_scorer_detail(gol_a: Any, gol_b: Any, marcatori_raw: Any) -> bool:
    """False se la gara ha gol ma nessun marcatore registrato (solo risultato).

    Una gara 0-0 non ha marcatori da registrare, quindi il dettaglio e' completo.
    """
    try:
        total = int(gol_a) + int(gol_b)
    except (TypeError, ValueError):
        return True
    return total == 0 or sum(parse_marcatori(marcatori_raw).values()) > 0


def serialize_marcatori(marcatori_dict: Dict[str, int]) -> str:
    """Serializza il dizionario marcatori in formato JSON compatto."""
    clean_dict = {k.strip(): int(v) for k, v in marcatori_dict.items() if int(v) > 0 and k.strip()}
    return json.dumps(clean_dict, ensure_ascii=False)


def filter_internal_matches(
    df_partite: pd.DataFrame, 
    gruppo_players: List[str], 
    strict: bool = True
) -> pd.DataFrame:
    """
    Filtra il DataFrame delle partite mantenendo solo quelle 'interne' al gruppo ristretto.
    - strict=True: TUTTI i giocatori scesi in campo in entrambi i team devono appartenere al gruppo ristretto.
    - strict=False: Almeno il 50% dei giocatori totali della partita appartiene al gruppo.
    """
    if df_partite.empty or not gruppo_players:
        return df_partite.copy() if not strict else pd.DataFrame(columns=df_partite.columns)

    gruppo_set = set(str(p).strip() for p in gruppo_players if str(p).strip())
    internal_indices = []

    for idx, match in df_partite.iterrows():
        raw_a = [p.strip() for p in str(match.get("squadra_a_giocatori", "")).split(",") if p.strip()]
        raw_b = [p.strip() for p in str(match.get("squadra_b_giocatori", "")).split(",") if p.strip()]
        all_p = raw_a + raw_b

        if not all_p:
            continue

        if strict:
            if all(p in gruppo_set for p in all_p):
                internal_indices.append(idx)
        else:
            in_group_count = sum(1 for p in all_p if p in gruppo_set)
            if in_group_count >= (len(all_p) / 2):
                internal_indices.append(idx)

    return df_partite.loc[internal_indices].copy().reset_index(drop=True)


# ==============================================================================
# 2. RATING ELO DINAMICO CON SCARTO RETI
# ==============================================================================
def calculate_elo_ratings(
    df_giocatori: pd.DataFrame, 
    df_partite: pd.DataFrame, 
    k_factor: float = 32.0, 
    initial_elo: float = 1500.0,
    giocatori_filtrati: Optional[List[str]] = None
) -> Tuple[Dict[str, float], Dict[str, List[Tuple[str, float]]]]:
    """
    Calcola il rating ELO dinamico per ogni giocatore basandosi sulla cronologia delle partite.
    Se specificato 'giocatori_filtrati', restituisce il rating e lo storico limitati a tali giocatori.
    """
    elo_ratings: Dict[str, float] = {}
    elo_history: Dict[str, List[Tuple[str, float]]] = {}

    # Inizializza tutti i giocatori registrati con 1500
    if not df_giocatori.empty and "nome_completo" in df_giocatori.columns:
        for nome in df_giocatori["nome_completo"].dropna().unique():
            nome_clean = str(nome).strip()
            if nome_clean:
                elo_ratings[nome_clean] = float(initial_elo)
                elo_history[nome_clean] = [("Inizio", float(initial_elo))]

    if not df_partite.empty:
        # Ordina cronologicamente in senso crescente (dalla più vecchia alla più recente)
        df_sorted = df_partite.copy()
        if "data" in df_sorted.columns and "id_partita" in df_sorted.columns:
            df_sorted = df_sorted.sort_values(by=["data", "id_partita"], ascending=[True, True])

        for _, match in df_sorted.iterrows():
            raw_a = str(match.get("squadra_a_giocatori", ""))
            raw_b = str(match.get("squadra_b_giocatori", ""))
            sq_a = [p.strip() for p in raw_a.split(",") if p.strip()]
            sq_b = [p.strip() for p in raw_b.split(",") if p.strip()]

            if not sq_a or not sq_b:
                continue

            # Inizializza eventuali giocatori non presenti nell'anagrafica
            for p in sq_a + sq_b:
                if p not in elo_ratings:
                    elo_ratings[p] = float(initial_elo)
                    elo_history[p] = [("Inizio", float(initial_elo))]

            gol_a = int(match.get("gol_squadra_a", 0))
            gol_b = int(match.get("gol_squadra_b", 0))

            # Media ELO dei team
            avg_elo_a = sum(elo_ratings[p] for p in sq_a) / len(sq_a)
            avg_elo_b = sum(elo_ratings[p] for p in sq_b) / len(sq_b)

            # Expected score
            exp_a = 1.0 / (1.0 + 10.0 ** ((avg_elo_b - avg_elo_a) / 400.0))

            # Actual score
            if gol_a > gol_b:
                score_a = 1.0
            elif gol_a < gol_b:
                score_a = 0.0
            else:
                score_a = 0.5

            # Scarto reti factor
            goal_diff = abs(gol_a - gol_b)
            margin_multiplier = 1.0 + math.log(1.0 + goal_diff)

            # Variazione ELO
            delta_elo = k_factor * margin_multiplier * (score_a - exp_a)

            # Aggiornamento
            label = f"{match.get('data', '')} (#{match.get('id_partita', '')})"
            for p in sq_a:
                elo_ratings[p] = round(elo_ratings[p] + delta_elo, 1)
                elo_history[p].append((label, elo_ratings[p]))

            for p in sq_b:
                elo_ratings[p] = round(elo_ratings[p] - delta_elo, 1)
                elo_history[p].append((label, elo_ratings[p]))

    if giocatori_filtrati is not None:
        filter_set = set(str(p).strip() for p in giocatori_filtrati if str(p).strip())
        elo_ratings = {k: v for k, v in elo_ratings.items() if k in filter_set}
        elo_history = {k: v for k, v in elo_history.items() if k in filter_set}

    return elo_ratings, elo_history


# ==============================================================================
# 3. GENERATORE SQUADRE EQUILIBRATE (ALGORITMO COMBINATORIO)
# ==============================================================================
SUPPORTED_TEAM_SIZES: List[int] = [4, 5, 6, 7, 8, 9, 10, 11]
DEFAULT_TEAM_SIZE: int = 5


def balance_teams(
    selected_players: List[str], 
    elo_ratings: Dict[str, float],
    team_size: Optional[int] = None
) -> Dict[str, Any]:
    """
    Dato un elenco di 2*N giocatori e i relativi rating ELO,
    esegue una ricerca esaustiva tra tutte le C(2N-1, N-1) suddivisioni possibili in 2 squadre da N.
    Minimizza la differenza assoluta tra la somma degli ELO di Squadra A e Squadra B.
    
    Restituisce un dizionario con la migliore configurazione trovata.
    """
    if team_size is not None:
        if team_size < 1:
            return {"error": f"Formato squadra non valido ({team_size})."}
        expected = 2 * team_size
        if len(selected_players) != expected:
            return {
                "error": f"Servono esattamente {expected} giocatori per il bilanciamento {team_size} vs {team_size} (selezionati: {len(selected_players)})."
            }
    elif len(selected_players) < 2 or len(selected_players) % 2 != 0:
        return {
            "error": f"Serve un numero pari di almeno 2 giocatori per il bilanciamento (selezionati: {len(selected_players)})."
        }

    players = [str(p).strip() for p in selected_players if str(p).strip()]
    if len(set(players)) != len(selected_players):
        return {
            "error": "L'elenco contiene giocatori duplicati o nomi non validi."
        }

    n = len(players) // 2
    scores = [float(elo_ratings.get(p, 1500.0)) for p in players]
    total_elo = sum(scores)
    first_score = scores[0]

    best_diff = float("inf")
    best_combo_idx: Tuple[int, ...] = ()
    best_sum_a = 0.0

    # C(2n - 1, n - 1) combinazioni univoche fissando players[0] in Squadra A
    for combo_idx in itertools.combinations(range(1, len(players)), n - 1):
        sum_a = first_score + sum(scores[i] for i in combo_idx)
        diff = abs(2.0 * sum_a - total_elo)

        if diff < best_diff:
            best_diff = diff
            best_combo_idx = combo_idx
            best_sum_a = sum_a

    team_a_indices = {0, *best_combo_idx}
    best_team_a = [players[i] for i in range(len(players)) if i in team_a_indices]
    best_team_b = [players[i] for i in range(len(players)) if i not in team_a_indices]
    best_sum_b = total_elo - best_sum_a

    avg_a = best_sum_a / float(n)
    avg_b = best_sum_b / float(n)

    return {
        "team_size": n,
        "team_a": sorted(best_team_a),
        "team_b": sorted(best_team_b),
        "elo_sum_a": round(best_sum_a, 1),
        "elo_sum_b": round(best_sum_b, 1),
        "elo_avg_a": round(avg_a, 1),
        "elo_avg_b": round(avg_b, 1),
        "diff_elo": round(best_diff, 1),
        "diff_avg_elo": round(abs(avg_a - avg_b), 1),
        "ratings_detail_a": {p: elo_ratings.get(p, 1500.0) for p in best_team_a},
        "ratings_detail_b": {p: elo_ratings.get(p, 1500.0) for p in best_team_b},
    }


# ==============================================================================
# ==============================================================================
# 4. CLASSIFICA GENERALE RENDIMENTO & STATISTICHE VOTI
# ==============================================================================
def calculate_player_vote_stats(
    df_partite: pd.DataFrame, 
    df_voti: pd.DataFrame,
    giocatori_filtrati: Optional[List[str]] = None
) -> Dict[str, Dict[str, Any]]:
    """
    Calcola per ciascun giocatore le metriche aggregate dei voti:
    - Titoli MVP (numero di volte in cui è risultato MVP del match)
    - Titoli Peggiore (numero di volte in cui è risultato peggiore in campo)
    - Media Voto Pagelle (media aritmetica complessiva di tutti i voti ricevuti)
    - Totale Voti Ricevuti
    """
    stats: Dict[str, Dict[str, Any]] = {}
    filter_set = set(str(p).strip() for p in giocatori_filtrati if str(p).strip()) if giocatori_filtrati is not None else None

    if df_voti is not None and "mvp_names" in df_voti.columns:
        match_ids = set(pd.to_numeric(df_partite.get("id_partita", pd.Series(dtype=float)), errors="coerce").dropna().astype(int))
        for _, final in df_voti.iterrows():
            if int(final["id_partita"]) not in match_ids:
                continue
            for field, count_field in [("mvp_names", "titoli_mvp"), ("worst_names", "titoli_peggiore")]:
                for name in final[field]:
                    if filter_set is not None and name not in filter_set:
                        continue
                    entry = stats.setdefault(name, {"titoli_mvp": 0, "titoli_peggiore": 0, "media_voto": None, "totale_voti": 0})
                    entry[count_field] += 1
        return stats

    if df_voti is None or df_voti.empty or "voto" not in df_voti.columns:
        return stats

    df_clean_voti = df_voti.copy()
    df_clean_voti["voto"] = pd.to_numeric(df_clean_voti["voto"], errors="coerce")
    df_clean_voti = df_clean_voti.dropna(subset=["voto"])

    mvp_counts: Dict[str, int] = {}
    worst_counts: Dict[str, int] = {}

    if not df_partite.empty and "id_partita" in df_partite.columns:
        for p_id in df_partite["id_partita"].unique():
            res = calculate_match_ratings(df_clean_voti, p_id)
            if res["has_votes"]:
                if res["mvp"] and res["mvp"].get("giocatore"):
                    m_name = str(res["mvp"]["giocatore"]).strip()
                    mvp_counts[m_name] = mvp_counts.get(m_name, 0) + 1
                if res["worst"] and res["worst"].get("giocatore"):
                    w_name = str(res["worst"]["giocatore"]).strip()
                    if res["mvp"] and w_name != str(res["mvp"]["giocatore"]).strip():
                        worst_counts[w_name] = worst_counts.get(w_name, 0) + 1

    # Calcolo medie complessive per giocatore
    if not df_clean_voti.empty and "giocatore" in df_clean_voti.columns:
        for player_name, group in df_clean_voti.groupby("giocatore"):
            p_str = str(player_name).strip()
            if filter_set is not None and p_str not in filter_set:
                continue
            votes_series = group["voto"]
            avg_rating = round(float(votes_series.mean()), 2)
            total_v = int(votes_series.count())
            stats[p_str] = {
                "titoli_mvp": mvp_counts.get(p_str, 0),
                "titoli_peggiore": worst_counts.get(p_str, 0),
                "media_voto": avg_rating,
                "totale_voti": total_v
            }

    # Assegna 0 e None per eventuali giocatori filtrati che non hanno voti
    if filter_set is not None:
        for p in filter_set:
            if p not in stats:
                stats[p] = {
                    "titoli_mvp": mvp_counts.get(p, 0),
                    "titoli_peggiore": worst_counts.get(p, 0),
                    "media_voto": None,
                    "totale_voti": 0
                }

    return stats


LEADERBOARD_WINDOW_OPTIONS: List[Optional[int]] = [None, 5, 10, 15, 20, 25]
LEADERBOARD_SORT_OPTIONS: List[str] = ["Punti", "Media Punti", "ELO", "% Vittoria"]


def sort_matches_chronologically(df_partite: pd.DataFrame) -> pd.DataFrame:
    """Ordina le partite in ordine cronologico crescente (data, id_partita)."""
    if df_partite is None or df_partite.empty:
        cols = df_partite.columns if df_partite is not None else []
        return pd.DataFrame(columns=cols)
    df_sorted = df_partite.copy()
    if "data" in df_sorted.columns and "id_partita" in df_sorted.columns:
        df_sorted = df_sorted.sort_values(by=["data", "id_partita"], ascending=[True, True])
    return df_sorted.reset_index(drop=True)


def slice_recent_matches(df_partite: pd.DataFrame, window: Optional[int] = None) -> pd.DataFrame:
    """Restituisce le ultime `window` partite globali ordinate cronologicamente (o tutte se window è None)."""
    df_sorted = sort_matches_chronologically(df_partite)
    if window is not None and window > 0 and len(df_sorted) > window:
        return df_sorted.tail(window).copy().reset_index(drop=True)
    return df_sorted


def _compute_window_elo_deltas(
    df_giocatori: pd.DataFrame,
    df_partite_all: pd.DataFrame,
    window: Optional[int] = None,
    k_factor: float = 32.0,
    initial_elo: float = 1500.0,
) -> Dict[str, float]:
    """Calcola la variazione ELO (Delta ELO) accumulata da ciascun giocatore nella finestra globale selezionata."""
    df_sorted = sort_matches_chronologically(df_partite_all)
    if df_sorted.empty:
        return {}

    elo: Dict[str, float] = {}
    if df_giocatori is not None and not df_giocatori.empty and "nome_completo" in df_giocatori.columns:
        for nome in df_giocatori["nome_completo"].dropna().unique():
            clean = str(nome).strip()
            if clean:
                elo[clean] = float(initial_elo)

    total_m = len(df_sorted)
    start_idx = max(0, total_m - window) if (window is not None and window > 0) else 0
    deltas: Dict[str, float] = {}

    for idx, match in df_sorted.iterrows():
        sq_a = [p.strip() for p in str(match.get("squadra_a_giocatori", "")).split(",") if p.strip()]
        sq_b = [p.strip() for p in str(match.get("squadra_b_giocatori", "")).split(",") if p.strip()]
        if not sq_a or not sq_b:
            continue

        for p in sq_a + sq_b:
            elo.setdefault(p, float(initial_elo))

        gol_a = int(match.get("gol_squadra_a", 0))
        gol_b = int(match.get("gol_squadra_b", 0))
        avg_a = sum(elo[p] for p in sq_a) / len(sq_a)
        avg_b = sum(elo[p] for p in sq_b) / len(sq_b)
        exp_a = 1.0 / (1.0 + 10.0 ** ((avg_b - avg_a) / 400.0))
        score_a = 1.0 if gol_a > gol_b else (0.0 if gol_a < gol_b else 0.5)
        margin_mult = 1.0 + math.log(1.0 + abs(gol_a - gol_b))
        raw_delta_a = k_factor * margin_mult * (score_a - exp_a)

        in_win = idx >= start_idx
        for p in sq_a:
            before = elo[p]
            after = round(before + raw_delta_a, 1)
            elo[p] = after
            if in_win:
                deltas[p] = round(deltas.get(p, 0.0) + (after - before), 1)
        for p in sq_b:
            before = elo[p]
            after = round(before - raw_delta_a, 1)
            elo[p] = after
            if in_win:
                deltas[p] = round(deltas.get(p, 0.0) + (after - before), 1)

    return deltas


def calculate_leaderboard(
    df_giocatori: pd.DataFrame, 
    df_partite: pd.DataFrame,
    elo_ratings: Optional[Dict[str, float]] = None,
    giocatori_filtrati: Optional[List[str]] = None,
    df_voti: Optional[pd.DataFrame] = None,
    window: Optional[int] = None,
    sort_by: str = "Punti",
) -> pd.DataFrame:
    """
    Calcola la classifica generale dei giocatori (su tutto lo storico o sulle ultime `window` gare globali):
    Punti (V*3 + P*1), Media Punti, Partite Giocate (PG), V, P, S, % Vittoria, ELO Attuale,
    Delta ELO, Ultimi 5 (basati sulle ultime 5 gare globali della finestra), Titoli MVP, Titoli Peggiore, Media Voto.
    Se passato 'giocatori_filtrati', include solo tali giocatori.
    """
    if elo_ratings is None:
        elo_ratings, _ = calculate_elo_ratings(df_giocatori, df_partite, giocatori_filtrati=giocatori_filtrati)

    df_window = slice_recent_matches(df_partite, window=window)
    elo_deltas = _compute_window_elo_deltas(df_giocatori, df_partite, window=window)
    vote_stats = calculate_player_vote_stats(df_window, df_voti, giocatori_filtrati=giocatori_filtrati) if df_voti is not None else {}

    cols_default = [
        "Giocatore", "Punti", "Media Punti", "PG", "V", "P", "S",
        "% Vittoria", "ELO", "Delta ELO", "Ultimi 5", "Esiti Ultimi 5",
        "Titoli MVP", "Titoli Peggiore", "Media Voto"
    ]
    if df_giocatori.empty:
        return pd.DataFrame(columns=cols_default)

    filter_set = set(str(p).strip() for p in giocatori_filtrati if str(p).strip()) if giocatori_filtrati is not None else None

    stats: Dict[str, Dict[str, Any]] = {}
    for _, row in df_giocatori.iterrows():
        nome = str(row["nome_completo"]).strip()
        if nome:
            if filter_set is None or nome in filter_set:
                stats[nome] = {"PG": 0, "V": 0, "P": 0, "S": 0}

    global_match_outcomes: List[Dict[str, str]] = []
    if not df_window.empty:
        for _, match in df_window.iterrows():
            raw_a = str(match.get("squadra_a_giocatori", ""))
            raw_b = str(match.get("squadra_b_giocatori", ""))
            sq_a = [p.strip() for p in raw_a.split(",") if p.strip()]
            sq_b = [p.strip() for p in raw_b.split(",") if p.strip()]
            if not sq_a and not sq_b:
                continue

            gol_a = int(match.get("gol_squadra_a", 0))
            gol_b = int(match.get("gol_squadra_b", 0))

            if gol_a > gol_b:
                esito_a, esito_b = "V", "S"
            elif gol_b > gol_a:
                esito_a, esito_b = "S", "V"
            else:
                esito_a, esito_b = "P", "P"

            match_map: Dict[str, str] = {}
            for p in sq_a:
                match_map[p] = esito_a
                if filter_set is not None and p not in filter_set:
                    continue
                if p not in stats:
                    stats[p] = {"PG": 0, "V": 0, "P": 0, "S": 0}
                stats[p]["PG"] += 1
                stats[p][esito_a] += 1

            for p in sq_b:
                match_map[p] = esito_b
                if filter_set is not None and p not in filter_set:
                    continue
                if p not in stats:
                    stats[p] = {"PG": 0, "V": 0, "P": 0, "S": 0}
                stats[p]["PG"] += 1
                stats[p][esito_b] += 1

            global_match_outcomes.append(match_map)

    recent_five_matches = global_match_outcomes[-5:]
    badge_map = {"V": "🟢V", "P": "🟡P", "S": "🔴S", "—": "⚪—"}
    rows = []
    for player, s in stats.items():
        pg = s["PG"]
        v = s["V"]
        p = s["P"]
        sc = s["S"]
        punti = (v * 3) + (p * 1)
        media_punti = round(punti / pg, 2) if pg > 0 else 0.0
        win_rate = round((v / pg * 100), 1) if pg > 0 else 0.0
        current_elo = round(float(elo_ratings.get(player, 1500.0)), 1)
        delta_elo = round(float(elo_deltas.get(player, 0.0)), 1)

        esiti_ultimi_5 = [m_map.get(player, "—") for m_map in recent_five_matches]
        last_five = " ".join(badge_map.get(o, o) for o in esiti_ultimi_5) if esiti_ultimi_5 else "—"

        p_vote_info = vote_stats.get(player, {})
        mvp_titles = p_vote_info.get("titoli_mvp", 0)
        worst_titles = p_vote_info.get("titoli_peggiore", 0)
        media_voto = p_vote_info.get("media_voto", None)

        rows.append({
            "Giocatore": player,
            "Punti": punti,
            "Media Punti": media_punti,
            "PG": pg,
            "V": v,
            "P": p,
            "S": sc,
            "% Vittoria": win_rate,
            "ELO": current_elo,
            "Delta ELO": delta_elo,
            "Ultimi 5": last_five,
            "Esiti Ultimi 5": esiti_ultimi_5,
            "Titoli MVP": mvp_titles,
            "Titoli Peggiore": worst_titles,
            "Media Voto": media_voto,
        })

    df_res = pd.DataFrame(rows)
    if not df_res.empty:
        sort_orders = {
            "Punti": (["Punti", "Media Punti", "% Vittoria", "ELO", "Titoli MVP", "PG", "Giocatore"], [False, False, False, False, False, False, True]),
            "Media Punti": (["Media Punti", "Punti", "% Vittoria", "ELO", "PG", "Giocatore"], [False, False, False, False, False, True]),
            "ELO": (["ELO", "Punti", "Media Punti", "% Vittoria", "PG", "Giocatore"], [False, False, False, False, False, True]),
            "% Vittoria": (["% Vittoria", "Punti", "Media Punti", "ELO", "PG", "Giocatore"], [False, False, False, False, False, True]),
        }
        sort_cols, sort_asc = sort_orders.get(sort_by, sort_orders["Punti"])
        df_res = df_res.sort_values(by=sort_cols, ascending=sort_asc).reset_index(drop=True)

    return df_res


# ==============================================================================
# 5. CLASSIFICA MARCATORI (SOLI GOL INDIVIDUALI, NO ASSIST)
# ==============================================================================
def calculate_scorers(
    df_giocatori: pd.DataFrame, 
    df_partite: pd.DataFrame,
    giocatori_filtrati: Optional[List[str]] = None
) -> pd.DataFrame:
    """
    Calcola la classifica dei marcatori basata esclusivamente sui gol individuali segnati.
    Metriche: Giocatore, Gol Totali, PG (Partite Giocate), Media Gol/Gara.
    Se passato 'giocatori_filtrati', limita il calcolo a tali giocatori.
    """
    if df_giocatori.empty and df_partite.empty:
        return pd.DataFrame(columns=["Giocatore", "Gol Totali", "PG", "Media Gol"])

    filter_set = set(str(p).strip() for p in giocatori_filtrati if str(p).strip()) if giocatori_filtrati is not None else None

    pg_dict: Dict[str, int] = {}
    gol_dict: Dict[str, int] = {}

    # Inizializza con giocatori registrati
    if not df_giocatori.empty:
        for nome in df_giocatori["nome_completo"].dropna().unique():
            nome_clean = str(nome).strip()
            if nome_clean:
                if filter_set is None or nome_clean in filter_set:
                    pg_dict[nome_clean] = 0
                    gol_dict[nome_clean] = 0

    if not df_partite.empty:
        for _, match in df_partite.iterrows():
            raw_a = str(match.get("squadra_a_giocatori", ""))
            raw_b = str(match.get("squadra_b_giocatori", ""))
            all_players = [p.strip() for p in (raw_a + "," + raw_b).split(",") if p.strip()]

            # Le gare registrate solo con il risultato non contano nelle medie gol.
            has_detail = has_scorer_detail(match.get("gol_squadra_a", 0), match.get("gol_squadra_b", 0), match.get("marcatori", ""))
            for p in set(all_players):
                if filter_set is not None and p not in filter_set:
                    continue
                if has_detail:
                    pg_dict[p] = pg_dict.get(p, 0) + 1
                if p not in gol_dict:
                    gol_dict[p] = 0
                if p not in pg_dict:
                    pg_dict[p] = 0

            # Parsing marcatori
            marcatori_raw = match.get("marcatori", "")
            match_goals = parse_marcatori(marcatori_raw)
            for p, g in match_goals.items():
                if filter_set is not None and p not in filter_set:
                    continue
                gol_dict[p] = gol_dict.get(p, 0) + int(g)

    rows = []
    for player, total_gol in gol_dict.items():
        pg = pg_dict.get(player, 0)
        media = round(total_gol / pg, 2) if pg > 0 else 0.0
        rows.append({
            "Giocatore": player,
            "Gol Totali": int(total_gol),
            "PG": int(pg),
            "Media Gol": media
        })

    df_scorers = pd.DataFrame(rows)
    if not df_scorers.empty:
        # Ordina: Gol Totali DESC -> Media Gol DESC -> PG ASC
        df_scorers = df_scorers.sort_values(
            by=["Gol Totali", "Media Gol", "PG", "Giocatore"],
            ascending=[False, False, True, True]
        ).reset_index(drop=True)

    return df_scorers


# ==============================================================================
# 6. STRISCE DI VITTORIE CONSECUTIVE (APERTA & RECORD PERSONALE)
# ==============================================================================
def calculate_win_streaks(
    df_giocatori: pd.DataFrame, 
    df_partite: pd.DataFrame,
    giocatori_filtrati: Optional[List[str]] = None
) -> pd.DataFrame:
    """
    Calcola per ciascun giocatore:
    - Striscia di vittorie consecutive APERTA (attuale).
    - Record personale storico di vittorie consecutive.
    Se passato 'giocatori_filtrati', calcola solo per i giocatori indicati.
    """
    if df_giocatori.empty and df_partite.empty:
        return pd.DataFrame(columns=["Giocatore", "Striscia Attuale", "Record Storico", "PG Totali"])

    filter_set = set(str(p).strip() for p in giocatori_filtrati if str(p).strip()) if giocatori_filtrati is not None else None

    df_sorted = df_partite.copy()
    if not df_sorted.empty and "data" in df_sorted.columns and "id_partita" in df_sorted.columns:
        df_sorted = df_sorted.sort_values(by=["data", "id_partita"], ascending=[True, True])

    history_outcomes: Dict[str, List[str]] = {}

    if not df_giocatori.empty:
        for nome in df_giocatori["nome_completo"].dropna().unique():
            nome_clean = str(nome).strip()
            if nome_clean:
                if filter_set is None or nome_clean in filter_set:
                    history_outcomes[nome_clean] = []

    if not df_sorted.empty:
        for _, match in df_sorted.iterrows():
            raw_a = [p.strip() for p in str(match.get("squadra_a_giocatori", "")).split(",") if p.strip()]
            raw_b = [p.strip() for p in str(match.get("squadra_b_giocatori", "")).split(",") if p.strip()]
            gol_a = int(match.get("gol_squadra_a", 0))
            gol_b = int(match.get("gol_squadra_b", 0))

            if gol_a > gol_b:
                esito_a, esito_b = "V", "S"
            elif gol_b > gol_a:
                esito_a, esito_b = "S", "V"
            else:
                esito_a, esito_b = "P", "P"

            for p in raw_a:
                if filter_set is not None and p not in filter_set:
                    continue
                if p not in history_outcomes:
                    history_outcomes[p] = []
                history_outcomes[p].append(esito_a)

            for p in raw_b:
                if filter_set is not None and p not in filter_set:
                    continue
                if p not in history_outcomes:
                    history_outcomes[p] = []
                history_outcomes[p].append(esito_b)

    rows = []
    for player, outcomes in history_outcomes.items():
        max_streak = 0
        current_run = 0
        for out in outcomes:
            if out == "V":
                current_run += 1
                if current_run > max_streak:
                    max_streak = current_run
            else:
                current_run = 0

        open_streak = 0
        for out in reversed(outcomes):
            if out == "V":
                open_streak += 1
            else:
                break

        rows.append({
            "Giocatore": player,
            "Striscia Attuale": open_streak,
            "Record Storico": max_streak,
            "PG Totali": len(outcomes)
        })

    df_streaks = pd.DataFrame(rows)
    if not df_streaks.empty:
        df_streaks = df_streaks.sort_values(
            by=["Striscia Attuale", "Record Storico", "PG Totali", "Giocatore"],
            ascending=[False, False, False, True]
        ).reset_index(drop=True)

    return df_streaks


# ==============================================================================
# 7. COPPIE D'ORO & RIVALI (AFFINITÀ & SCONTRI DIRETTI H2H)
# ==============================================================================
def calculate_golden_duos_and_rivalries(
    df_partite: pd.DataFrame, 
    min_games_together: int = 3,
    giocatori_filtrati: Optional[List[str]] = None
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Calcola:
    1. Coppie d'Oro: Percentuale di vittoria quando due giocatori giocano nella stessa squadra (min_games >= 3).
    2. Rivali (Scontri Diretti / H2H): Vittorie, Pareggi, Sconfitte quando due giocatori si affrontano da avversari.
    Se passato 'giocatori_filtrati', calcola coppie e rivali solo per combinazioni di membri filtrati.
    """
    if df_partite.empty:
        empty_duos = pd.DataFrame(columns=["Coppia", "Giocatore 1", "Giocatore 2", "PG Insieme", "V Insieme", "% Vittoria Insieme"])
        empty_rivals = pd.DataFrame(columns=["Giocatore A", "Giocatore B", "Scontri Diretti", "Vittorie A", "Vittorie B", "Pareggi"])
        return empty_duos, empty_rivals

    filter_set = set(str(p).strip() for p in giocatori_filtrati if str(p).strip()) if giocatori_filtrati is not None else None

    duo_stats: Dict[Tuple[str, str], Dict[str, int]] = {}
    rival_stats: Dict[Tuple[str, str], Dict[str, int]] = {}

    for _, match in df_partite.iterrows():
        raw_a = sorted([p.strip() for p in str(match.get("squadra_a_giocatori", "")).split(",") if p.strip()])
        raw_b = sorted([p.strip() for p in str(match.get("squadra_b_giocatori", "")).split(",") if p.strip()])
        gol_a = int(match.get("gol_squadra_a", 0))
        gol_b = int(match.get("gol_squadra_b", 0))

        if filter_set is not None:
            raw_a_filtered = [p for p in raw_a if p in filter_set]
            raw_b_filtered = [p for p in raw_b if p in filter_set]
        else:
            raw_a_filtered = raw_a
            raw_b_filtered = raw_b

        # 1. Compagni in Squadra A
        for p1, p2 in itertools.combinations(raw_a_filtered, 2):
            pair = tuple(sorted([p1, p2]))
            if pair not in duo_stats:
                duo_stats[pair] = {"PG": 0, "V": 0, "P": 0, "S": 0}
            duo_stats[pair]["PG"] += 1
            if gol_a > gol_b:
                duo_stats[pair]["V"] += 1
            elif gol_a == gol_b:
                duo_stats[pair]["P"] += 1
            else:
                duo_stats[pair]["S"] += 1

        # 2. Compagni in Squadra B
        for p1, p2 in itertools.combinations(raw_b_filtered, 2):
            pair = tuple(sorted([p1, p2]))
            if pair not in duo_stats:
                duo_stats[pair] = {"PG": 0, "V": 0, "P": 0, "S": 0}
            duo_stats[pair]["PG"] += 1
            if gol_b > gol_a:
                duo_stats[pair]["V"] += 1
            elif gol_b == gol_a:
                duo_stats[pair]["P"] += 1
            else:
                duo_stats[pair]["S"] += 1

        # 3. Avversari Squadra A vs Squadra B
        for p1 in raw_a_filtered:
            for p2 in raw_b_filtered:
                pair = tuple(sorted([p1, p2]))
                if pair not in rival_stats:
                    rival_stats[pair] = {"PG": 0, "V_p1": 0, "V_p2": 0, "P": 0}
                rival_stats[pair]["PG"] += 1
                if gol_a > gol_b:
                    if pair[0] == p1:
                        rival_stats[pair]["V_p1"] += 1
                    else:
                        rival_stats[pair]["V_p2"] += 1
                elif gol_b > gol_a:
                    if pair[0] == p2:
                        rival_stats[pair]["V_p1"] += 1
                    else:
                        rival_stats[pair]["V_p2"] += 1
                else:
                    rival_stats[pair]["P"] += 1

    # Costruzione DataFrame Coppie d'Oro
    duo_rows = []
    for (p1, p2), s in duo_stats.items():
        if s["PG"] >= min_games_together:
            win_rate = round((s["V"] / s["PG"]) * 100, 1)
            duo_rows.append({
                "Coppia": f"{p1} & {p2}",
                "Giocatore 1": p1,
                "Giocatore 2": p2,
                "PG Insieme": s["PG"],
                "V Insieme": s["V"],
                "P Insieme": s["P"],
                "S Insieme": s["S"],
                "% Vittoria Insieme": win_rate
            })

    df_duos = pd.DataFrame(duo_rows)
    if not df_duos.empty:
        df_duos = df_duos.sort_values(
            by=["% Vittoria Insieme", "V Insieme", "PG Insieme"],
            ascending=[False, False, False]
        ).reset_index(drop=True)

    # Costruzione DataFrame Rivali
    rival_rows = []
    for (p1, p2), s in rival_stats.items():
        p_first = p1
        p_second = p2
        v_first = s["V_p1"]
        v_second = s["V_p2"]
        rival_rows.append({
            "Giocatore A": p_first,
            "Giocatore B": p_second,
            "Scontri Diretti": s["PG"],
            f"Vittorie {p_first}": v_first,
            f"Vittorie {p_second}": v_second,
            "Pareggi": s["P"],
        })

    df_rivals = pd.DataFrame(rival_rows)
    if not df_rivals.empty:
        df_rivals = df_rivals.sort_values(by=["Scontri Diretti"], ascending=False).reset_index(drop=True)

    return df_duos, df_rivals


# ==============================================================================
# 8. PAGELLE, MEDIE VOTI & PROCLAMAZIONE MVP
# ==============================================================================
def calculate_match_ratings(
    df_voti: pd.DataFrame, 
    id_partita: int
) -> Dict[str, Any]:
    """
    Calcola le statistiche dei voti per una determinata partita:
    - Media voto per ciascun giocatore sceso in campo
    - Proclamazione automatica MVP (media più alta)
    - Menzione peggiore in campo (media più bassa)
    - Lista commenti ricevuti
    """
    if df_voti.empty or "id_partita" not in df_voti.columns:
        return {"has_votes": False, "ratings": pd.DataFrame(), "mvp": None, "worst": None, "comments": []}

    df_match_votes = df_voti[df_voti["id_partita"].astype(str) == str(id_partita)].copy()
    if df_match_votes.empty:
        return {"has_votes": False, "ratings": pd.DataFrame(), "mvp": None, "worst": None, "comments": []}

    if "mvp_names" in df_match_votes.columns:
        final = df_match_votes.iloc[-1]
        def award(field):
            names = final[field + "_names"]
            return {"giocatore": " · ".join(names), "giocatori": names, "media": None,
                    "voti_ricevuti": int(final[field + "_votes"])} if names else None
        return {"has_votes": True, "ratings": pd.DataFrame(), "mvp": award("mvp"),
                "worst": award("worst"), "comments": []}

    df_match_votes["voto"] = pd.to_numeric(df_match_votes["voto"], errors="coerce")
    df_match_votes = df_match_votes.dropna(subset=["voto"])

    if df_match_votes.empty:
        return {"has_votes": False, "ratings": pd.DataFrame(), "mvp": None, "worst": None, "comments": []}

    # Raggruppa per giocatore
    grouped = df_match_votes.groupby("giocatore")["voto"].agg(["mean", "count", "min", "max"]).reset_index()
    grouped.columns = ["Giocatore", "Media Voto", "Numero Voti", "Min", "Max"]
    grouped["Media Voto"] = grouped["Media Voto"].round(2)
    grouped = grouped.sort_values(by=["Media Voto", "Numero Voti"], ascending=[False, False]).reset_index(drop=True)

    mvp_info = None
    worst_info = None
    if not grouped.empty:
        best_row = grouped.iloc[0]
        mvp_info = {
            "giocatore": best_row["Giocatore"],
            "media": best_row["Media Voto"],
            "voti_ricevuti": int(best_row["Numero Voti"])
        }

        worst_row = grouped.iloc[-1]
        worst_info = {
            "giocatore": worst_row["Giocatore"],
            "media": worst_row["Media Voto"],
            "voti_ricevuti": int(worst_row["Numero Voti"])
        }

    # Commenti
    comments = []
    if "commento" in df_match_votes.columns:
        df_comms = df_match_votes[df_match_votes["commento"].fillna("").astype(str).str.strip() != ""]
        for _, c_row in df_comms.iterrows():
            comments.append({
                "votante": c_row.get("votante", "Anonimo"),
                "giocatore": c_row.get("giocatore", ""),
                "voto": c_row.get("voto", ""),
                "commento": c_row.get("commento", "")
            })

    return {
        "has_votes": True,
        "ratings": grouped,
        "mvp": mvp_info,
        "worst": worst_info,
        "comments": comments
    }


def calculate_season_mvp_leaderboard(
    df_partite: pd.DataFrame, 
    df_voti: pd.DataFrame
) -> pd.DataFrame:
    """
    Calcola la classifica stagionale dei voti e degli MVP vinti.
    """
    if df_voti.empty or "voto" not in df_voti.columns:
        return pd.DataFrame(columns=["Giocatore", "Media Voto Stagionale", "Voti Ricevuti", "Titoli MVP"])

    df_clean = df_voti.copy()
    df_clean["voto"] = pd.to_numeric(df_clean["voto"], errors="coerce")
    df_clean = df_clean.dropna(subset=["voto"])

    if df_clean.empty:
        return pd.DataFrame(columns=["Giocatore", "Media Voto Stagionale", "Voti Ricevuti", "Titoli MVP"])

    mvp_counts: Dict[str, int] = {}
    if not df_partite.empty and "id_partita" in df_partite.columns:
        for p_id in df_partite["id_partita"].unique():
            res = calculate_match_ratings(df_voti, p_id)
            if res["has_votes"] and res["mvp"]:
                mvp_name = res["mvp"]["giocatore"]
                mvp_counts[mvp_name] = mvp_counts.get(mvp_name, 0) + 1

    grouped = df_clean.groupby("giocatore")["voto"].agg(["mean", "count"]).reset_index()
    grouped.columns = ["Giocatore", "Media Voto Stagionale", "Voti Ricevuti"]
    grouped["Media Voto Stagionale"] = grouped["Media Voto Stagionale"].round(2)
    grouped["Titoli MVP"] = grouped["Giocatore"].map(lambda x: mvp_counts.get(x, 0))

    grouped = grouped.sort_values(by=["Titoli MVP", "Media Voto Stagionale", "Voti Ricevuti"], ascending=[False, False, False]).reset_index(drop=True)
    return grouped


# ==============================================================================
# 9. ATTRIBUTI STILE FIFA / EA SPORTS FC & METRICHE RADAR CHART (DOMAIN PURE)
# ==============================================================================
def calculate_player_fifa_stats(
    player_name: str, df_giocatori: pd.DataFrame, df_partite: pd.DataFrame,
    df_voti: Optional[pd.DataFrame] = None, elo_ratings: Optional[Dict[str, float]] = None,
    giocatori_filtrati: Optional[List[str]] = None, rating_context=None
) -> Dict[str, Any]:
    """Compatibility entry point for the seasonal Rating Cambo model."""
    from ratings import calculate_player_stats
    return calculate_player_stats(player_name, df_giocatori, df_partite, df_voti,
                                  elo_ratings, giocatori_filtrati, rating_context)


def calculate_radar_metrics(
    player_name: str, df_giocatori: pd.DataFrame, df_partite: pd.DataFrame,
    df_voti: Optional[pd.DataFrame] = None, elo_ratings: Optional[Dict[str, float]] = None,
    giocatori_filtrati: Optional[List[str]] = None, rating_context=None
) -> Dict[str, Any]:
    """Compatibility entry point: comparison has the active rating components."""
    from ratings import calculate_comparison
    return calculate_comparison(player_name, df_giocatori, df_partite, df_voti,
                                elo_ratings, giocatori_filtrati, rating_context)


# ==============================================================================
# 10. STATI DI FORMA, MOMENTUM & STRISCE ATTIVE (SOFASCORE / EA FC LIVE FORM)
# ==============================================================================
FORM_WINDOW_OPTIONS: List[Optional[int]] = [3, 5, 10, 15, 20, 25, None]
DEFAULT_FORM_WINDOW: Optional[int] = 5


def _tail_streak(outcomes: List[str], accepted: set) -> int:
    count = 0
    for res in reversed(outcomes):
        if res in accepted:
            count += 1
        else:
            break
    return count


def calculate_form_analysis(
    df_giocatori: pd.DataFrame,
    df_partite: pd.DataFrame,
    window: Optional[int] = DEFAULT_FORM_WINDOW,
    giocatori_filtrati: Optional[List[str]] = None,
    min_games_podium: int = 2,
    k_factor: float = 32.0,
    initial_elo: float = 1500.0,
) -> Dict[str, Any]:
    """
    Analizza lo stato di forma dei giocatori sulle ultime `window` partite GLOBALI disputate dal gruppo
    (oppure su tutte le partite se `window is None`).
    Se un giocatore non era presente in una delle gare della finestra globale, quella gara resta
    registrata come assenza ('—') senza andare a ripescare partite personali più vecchie.

    Restituisce:
    - table: DataFrame completo ordinato per presenza attiva e Indice Forma (0-100)
    - top_on_fire: lista dei migliori 3 giocatori in forma (con almeno min_games_podium gare nella finestra)
    - top_cold: lista dei 3 giocatori meno in forma (con almeno min_games_podium gare nella finestra)
    - awards: dizionario con i primati attuali (striscia vittorie, imbattibilità, digiuno, balzo/crollo ELO, bomber)
    - elo_history: storico ELO per giocatore allineato alle gare globali della finestra
    - effective_min_games: soglia presenze effettivamente applicata ai podi
    - window_matches_count: numero effettivo di partite globali incluse nella finestra
    """
    empty_cols = [
        "Giocatore", "Stato", "Freccia", "Indice Forma", "Ultime Gare", "Presenze",
        "PG Periodo", "Finestra Gare", "V", "P", "S", "Punti Periodo", "Media Punti Periodo",
        "% Vitt. Periodo", "% Vitt. Storica", "Trend PPG", "Delta ELO", "ELO Attuale",
        "Diff. Reti", "Gol Periodo", "Serie Vittorie", "Imbattibilita", "Digiuno Vittorie", "Serie Sconfitte"
    ]
    if df_partite is None or df_partite.empty:
        return {
            "table": pd.DataFrame(columns=empty_cols),
            "top_on_fire": [],
            "top_cold": [],
            "awards": {},
            "elo_history": {},
            "effective_min_games": 0,
            "window_matches_count": 0,
        }

    filter_set = (
        set(str(p).strip() for p in giocatori_filtrati if str(p).strip())
        if giocatori_filtrati is not None
        else None
    )

    elo: Dict[str, float] = {}
    if df_giocatori is not None and not df_giocatori.empty and "nome_completo" in df_giocatori.columns:
        for nome in df_giocatori["nome_completo"].dropna().unique():
            clean = str(nome).strip()
            if clean:
                elo[clean] = float(initial_elo)

    df_sorted = sort_matches_chronologically(df_partite)

    # 1. Passaggio cronologico completo per calcolare l'ELO reale e mappare ogni partita globale
    career_by_player: Dict[str, List[Dict[str, Any]]] = {}
    global_matches: List[Dict[str, Any]] = []

    for _, match in df_sorted.iterrows():
        sq_a = [p.strip() for p in str(match.get("squadra_a_giocatori", "")).split(",") if p.strip()]
        sq_b = [p.strip() for p in str(match.get("squadra_b_giocatori", "")).split(",") if p.strip()]
        if not sq_a or not sq_b:
            continue

        for p in sq_a + sq_b:
            elo.setdefault(p, float(initial_elo))

        elo_before_snapshot = dict(elo)

        gol_a = int(match.get("gol_squadra_a", 0))
        gol_b = int(match.get("gol_squadra_b", 0))
        avg_a = sum(elo[p] for p in sq_a) / len(sq_a)
        avg_b = sum(elo[p] for p in sq_b) / len(sq_b)
        exp_a = 1.0 / (1.0 + 10.0 ** ((avg_b - avg_a) / 400.0))

        if gol_a > gol_b:
            score_a = 1.0
        elif gol_a < gol_b:
            score_a = 0.0
        else:
            score_a = 0.5

        margin_mult = 1.0 + math.log(1.0 + abs(gol_a - gol_b))
        raw_delta_a = k_factor * margin_mult * (score_a - exp_a)

        goals_map = parse_marcatori(match.get("marcatori", ""))
        goals_known = has_scorer_detail(gol_a, gol_b, match.get("marcatori", ""))
        match_id = match.get("id_partita", "")
        date_str = str(match.get("data", ""))
        label = f"{date_str} (#{match_id})"

        participants_rec: Dict[str, Dict[str, Any]] = {}
        for roster, own_g, opp_g, signed_delta in [
            (sq_a, gol_a, gol_b, raw_delta_a),
            (sq_b, gol_b, gol_a, -raw_delta_a),
        ]:
            res_char = "V" if own_g > opp_g else ("P" if own_g == opp_g else "S")
            pts = 3 if res_char == "V" else (1 if res_char == "P" else 0)
            gd = own_g - opp_g
            for p in roster:
                elo_before = elo[p]
                elo_after = round(elo_before + signed_delta, 1)
                elo[p] = elo_after
                rec = {
                    "match_id": match_id,
                    "date": date_str,
                    "label": label,
                    "result": res_char,
                    "points": pts,
                    "goal_diff": gd,
                    "goals": int(goals_map.get(p, 0)),
                    "goals_known": goals_known,
                    "elo_before": elo_before,
                    "elo_after": elo_after,
                    "delta_elo": round(elo_after - elo_before, 1),
                }
                participants_rec[p] = rec
                career_by_player.setdefault(p, []).append(rec)

        global_matches.append({
            "match_id": match_id,
            "date": date_str,
            "label": label,
            "participants": participants_rec,
            "elo_before_snapshot": elo_before_snapshot,
            "elo_after_snapshot": dict(elo),
        })

    if not global_matches:
        return {
            "table": pd.DataFrame(columns=empty_cols),
            "top_on_fire": [],
            "top_cold": [],
            "awards": {},
            "elo_history": {},
            "effective_min_games": 0,
            "window_matches_count": 0,
        }

    # 2. Taglio della Finestra Globale (ultime W partite disputate complessivamente)
    window_matches = (
        global_matches[-window:]
        if (window is not None and window > 0)
        else list(global_matches)
    )
    w_len = len(window_matches)
    global_weights = (
        [1.0]
        if w_len == 1
        else [0.6 + 0.8 * (idx / float(w_len - 1)) for idx in range(w_len)]
    )
    start_label = "Inizio finestra" if w_len < len(global_matches) else "Inizio"

    badge_map = {"V": "🟢V", "P": "🟡P", "S": "🔴S", "—": "⚪—"}
    rows: List[Dict[str, Any]] = []
    elo_history_window: Dict[str, List[Tuple[str, float]]] = {}

    for player, all_recs in career_by_player.items():
        if filter_set is not None and player not in filter_set:
            continue
        if not all_recs:
            continue

        # Timeline ELO allineata alle gare globali della finestra (piatta nei turni di assenza)
        base_elo = float(window_matches[0]["elo_before_snapshot"].get(player, initial_elo))
        pts_timeline = [(start_label, base_elo)]
        for wm in window_matches:
            pts_timeline.append((wm["label"], float(wm["elo_after_snapshot"].get(player, base_elo))))
        elo_history_window[player] = pts_timeline

        # Slot del giocatore su ciascuna gara della finestra globale (None = assente)
        window_slots: List[Optional[Dict[str, Any]]] = [
            wm["participants"].get(player) for wm in window_matches
        ]
        esiti_window: List[str] = [slot["result"] if slot is not None else "—" for slot in window_slots]
        played_pairs: List[Tuple[float, Dict[str, Any]]] = [
            (gw, slot) for gw, slot in zip(global_weights, window_slots) if slot is not None
        ]
        rec_played = [slot for _, slot in played_pairs]
        n_rec = len(rec_played)
        attendance_ratio = n_rec / float(w_len) if w_len > 0 else 0.0

        # Statistiche storiche complessive
        total_pg = len(all_recs)
        v_all = sum(1 for r in all_recs if r["result"] == "V")
        win_rate_all = round(100.0 * v_all / float(total_pg), 1)
        career_ppg = sum(r["points"] for r in all_recs) / float(total_pg)

        # Strisce attualmente aperte sulla sequenza GLOBALE (un'assenza interrompe la striscia attiva)
        all_global_outcomes = [
            gm["participants"][player]["result"] if player in gm["participants"] else "—"
            for gm in global_matches
        ]
        win_streak = _tail_streak(all_global_outcomes, {"V"})
        unbeaten_streak = _tail_streak(all_global_outcomes, {"V", "P"})
        winless_streak = _tail_streak(all_global_outcomes, {"P", "S"})
        loss_streak = _tail_streak(all_global_outcomes, {"S"})

        delta_elo_sum = round(pts_timeline[-1][1] - pts_timeline[0][1], 1)

        if n_rec == 0:
            # Nessuna presenza nelle ultime W gare globali
            form_index = 0.0
            v_rec = p_rec = s_rec = pts_rec = gd_sum = goals_sum = known_count = 0
            media_pts_rec = 0.0
            win_rate_rec = 0.0
            ppg_delta = round(-career_ppg, 2)
            status_code, status_label, arrow = "absent", "👻 Assente", "⏸️"
        else:
            # 1. Punti ponderati sulla posizione temporale nella finestra globale (55%)
            w_sum = sum(gw for gw, _ in played_pairs)
            weighted_pts_norm = sum(gw * (r["points"] / 3.0) for gw, r in played_pairs) / w_sum

            # 2. Momentum ELO medio per gara giocata nella finestra (30%)
            avg_delta_elo = delta_elo_sum / float(n_rec)
            elo_norm = 0.5 + 0.5 * math.tanh(avg_delta_elo / 22.0)

            # 3. Impatto differenza reti squadra + media gol individuali noti (15%)
            gd_sum = sum(r["goal_diff"] for r in rec_played)
            avg_gd = gd_sum / float(n_rec)
            known_goal_recs = [r for r in rec_played if r["goals_known"]]
            known_count = len(known_goal_recs)
            goals_sum = sum(r["goals"] for r in known_goal_recs)
            gpg_rec = (goals_sum / float(known_count)) if known_goal_recs else 0.0
            gd_norm = 0.5 + 0.5 * math.tanh((avg_gd + 0.35 * gpg_rec) / 4.0)

            raw_form_index = 100.0 * (0.55 * weighted_pts_norm + 0.30 * elo_norm + 0.15 * gd_norm)
            # Smorzamento verso il neutro (50) proporzionale alle presenze effettive nella finestra globale (PG / W)
            form_index = round(50.0 + attendance_ratio * (raw_form_index - 50.0), 1)

            v_rec = sum(1 for r in rec_played if r["result"] == "V")
            p_rec = sum(1 for r in rec_played if r["result"] == "P")
            s_rec = sum(1 for r in rec_played if r["result"] == "S")
            pts_rec = sum(r["points"] for r in rec_played)
            media_pts_rec = round(pts_rec / float(n_rec), 2)
            win_rate_rec = round(100.0 * v_rec / float(n_rec), 1)
            recent_ppg = pts_rec / float(n_rec)
            ppg_delta = round(recent_ppg - career_ppg, 2)
            eff_ppg_delta = ppg_delta * attendance_ratio

            # Classificazione Stato Momentum (stile EA Sports FC Live Form)
            if form_index >= 72.0 or win_streak >= 3 or (form_index >= 66.0 and eff_ppg_delta >= 0.45):
                status_code, status_label, arrow = "on_fire", "🔥 On Fire", "⬆️"
            elif form_index >= 58.0 or eff_ppg_delta >= 0.30:
                status_code, status_label, arrow = "rising", "↗️ In Crescita", "↗️"
            elif form_index <= 28.0 or loss_streak >= 3 or (winless_streak >= 4 and form_index <= 38.0):
                status_code, status_label, arrow = "crisis", "🧊 In Crisi", "⬇️"
            elif form_index <= 42.0 or eff_ppg_delta <= -0.30:
                status_code, status_label, arrow = "falling", "↘️ In Calo", "↘️"
            else:
                status_code, status_label, arrow = "stable", "➡️ Stabile", "➡️"

        # Sequenza visiva esiti sulla finestra globale (fino agli ultimi 8 slot)
        display_outcomes = esiti_window[-8:]
        outcomes_badges = " ".join(badge_map[o] for o in display_outcomes)
        if len(esiti_window) > 8:
            outcomes_badges = f"… {outcomes_badges}"

        rows.append({
            "Giocatore": player,
            "Attivo Periodo": n_rec > 0,
            "Stato": status_label,
            "StatoCode": status_code,
            "Freccia": arrow,
            "Indice Forma": form_index,
            "Ultime Gare": outcomes_badges,
            "Esiti Lista": esiti_window,
            "Presenze": f"{n_rec}/{w_len}",
            "PG Periodo": n_rec,
            "Finestra Gare": w_len,
            "PG Totali": total_pg,
            "V": v_rec,
            "P": p_rec,
            "S": s_rec,
            "Punti Periodo": pts_rec,
            "Media Punti Periodo": media_pts_rec,
            "% Vitt. Periodo": win_rate_rec,
            "% Vitt. Storica": win_rate_all,
            "Trend PPG": ppg_delta,
            "Delta ELO": delta_elo_sum,
            "ELO Attuale": elo[player],
            "Diff. Reti": gd_sum,
            "Gol Periodo": goals_sum,
            "Gare Gol Note": known_count,
            "Serie Vittorie": win_streak,
            "Imbattibilita": unbeaten_streak,
            "Digiuno Vittorie": winless_streak,
            "Serie Sconfitte": loss_streak,
        })

    if not rows:
        return {
            "table": pd.DataFrame(columns=empty_cols),
            "top_on_fire": [],
            "top_cold": [],
            "awards": {},
            "elo_history": {},
            "effective_min_games": 0,
            "window_matches_count": w_len,
        }

    df_table = pd.DataFrame(rows).sort_values(
        by=["Attivo Periodo", "Indice Forma", "Punti Periodo", "Delta ELO", "Diff. Reti", "Giocatore"],
        ascending=[False, False, False, False, False, True],
    ).reset_index(drop=True)

    active_records = [r for r in df_table.to_dict("records") if r["PG Periodo"] > 0]
    max_pg_period = max((int(r["PG Periodo"]) for r in active_records), default=0)
    effective_min = min(max(1, min_games_podium), max_pg_period) if max_pg_period > 0 else 0
    eligible = [r for r in active_records if r["PG Periodo"] >= effective_min] if effective_min > 0 else []

    top_on_fire = eligible[:3]
    on_fire_names = {r["Giocatore"] for r in top_on_fire}

    cold_sorted = sorted(
        eligible,
        key=lambda r: (r["Indice Forma"], r["Punti Periodo"], r["Delta ELO"], r["Diff. Reti"], r["Giocatore"]),
    )
    cold_non_overlap = [r for r in cold_sorted if r["Giocatore"] not in on_fire_names]
    top_cold = (cold_non_overlap if len(cold_non_overlap) >= min(3, len(eligible)) else cold_sorted)[:3]

    # Premi / Strisce attuali (calcolati sui giocatori attivi)
    awards: Dict[str, Any] = {
        "best_win_streak": None,
        "best_unbeaten_streak": None,
        "worst_winless_streak": None,
        "worst_loss_streak": None,
        "best_elo_gain": None,
        "worst_elo_drop": None,
        "hot_scorer": None,
    }
    if active_records:
        best_win = max(active_records, key=lambda r: (r["Serie Vittorie"], r["Indice Forma"]))
        best_unbeaten = max(active_records, key=lambda r: (r["Imbattibilita"], r["Serie Vittorie"], r["Indice Forma"]))
        worst_winless = max(active_records, key=lambda r: (r["Digiuno Vittorie"], r["Serie Sconfitte"], -r["Indice Forma"]))
        worst_loss = max(active_records, key=lambda r: (r["Serie Sconfitte"], r["Digiuno Vittorie"], -r["Indice Forma"]))
        hot_scorer = max(active_records, key=lambda r: (r["Gol Periodo"], -max(1, r["Gare Gol Note"]), r["Indice Forma"]))

        awards["best_win_streak"] = best_win if best_win["Serie Vittorie"] > 0 else None
        awards["best_unbeaten_streak"] = best_unbeaten if best_unbeaten["Imbattibilita"] > 0 else None
        awards["worst_winless_streak"] = worst_winless if worst_winless["Digiuno Vittorie"] > 0 else None
        awards["worst_loss_streak"] = worst_loss if worst_loss["Serie Sconfitte"] > 0 else None
        awards["hot_scorer"] = hot_scorer if hot_scorer["Gol Periodo"] > 0 else None

    if eligible:
        best_elo = max(eligible, key=lambda r: (r["Delta ELO"], r["Indice Forma"]))
        worst_elo = min(eligible, key=lambda r: (r["Delta ELO"], r["Indice Forma"]))
        awards["best_elo_gain"] = best_elo if best_elo["Delta ELO"] > 0 else best_elo
        awards["worst_elo_drop"] = worst_elo if worst_elo["Delta ELO"] < 0 else worst_elo

    return {
        "table": df_table,
        "top_on_fire": top_on_fire,
        "top_cold": top_cold,
        "awards": awards,
        "elo_history": elo_history_window,
        "effective_min_games": effective_min,
        "window_matches_count": w_len,
    }
