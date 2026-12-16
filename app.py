"""
================================================================================
CALCETTO STATS & MANAGER - Web Application
Autenticazione PIN a doppio livello (Viewer / Admin)
Stack: Streamlit, Pandas, Google Sheets (gspread), Fallback CSV Locale
================================================================================
"""

import os
import json
import math
from typing import Optional
from datetime import date, datetime
import pandas as pd
import streamlit as st

# Import dei moduli dedicati (Clean Architecture / DDD)
import logic
import ratings
import rating_ui
import storage
import ui_components
import voting

# ==============================================================================
# 1. CONFIGURAZIONE PAGINA & INIEZIONE DESIGN SYSTEM GLOBALE
# ==============================================================================
st.set_page_config(
    page_title="Calcetto Stats & Manager",
    page_icon="⚽",
    layout="wide",
    initial_sidebar_state="auto"
)

# Iniezione Dark Modern Stadium & Glassmorphism Theme
ui_components.inject_custom_theme()


# ==============================================================================
# 2. SISTEMA DI AUTENTICAZIONE & CONTROLLO ACCESSI (PIN GATE)
# ==============================================================================
PIN_VIEWER = "5678"


def _has_configured_secrets() -> bool:
    """Restituisce True se st.secrets contiene almeno una chiave configurata."""
    try:
        return bool(hasattr(st, "secrets") and len(st.secrets) > 0)
    except Exception:
        return False


def render_pin_gate():
    """Mostra la schermata di login con verifica PIN interattiva in stile Apple iOS Lockscreen Keypad."""
    # Recupero stato persistenza per indicatore card e diagnostica
    _, _, _, _, storage_source, storage_error = storage.load_data()

    # Consuma subito l'errore pendente così non resta incastrato nei rerun successivi
    pending_error = st.session_state.pop("pin_error", None)
    if isinstance(pending_error, dict):
        err_msg = str(pending_error.get("msg", ""))
        err_nonce = pending_error.get("nonce")
    elif pending_error:
        err_msg = str(pending_error)
        err_nonce = st.session_state.get("last_pin_event")
    else:
        err_msg = ""
        err_nonce = None

    pin_event = ui_components.render_ios_pin_keypad(
        title="Inserisci il codice PIN",
        subtitle="4 digit code per sbloccare l'applicazione",
        storage_source=storage_source,
        error_msg=err_msg,
        error_nonce=err_nonce
    )
    
    if pin_event and pin_event["nonce"] != st.session_state.get("last_pin_event"):
        st.session_state["last_pin_event"] = pin_event["nonce"]
        entered_pin = str(pin_event["pin"]).strip()

        # Il PIN pubblico Viewer (5678) resta sempre accessibile anche dopo tentativi Admin errati
        if voting.hmac.compare_digest(entered_pin, PIN_VIEWER):
            st.session_state["authenticated"] = True
            st.session_state["user_role"] = "viewer"
            st.session_state.pop("admin_signature", None)
            st.session_state.pop("pin_error", None)
            st.rerun()

        try:
            voting.check_attempts("app")
            secret_pin = voting.admin_pin()
            if secret_pin and voting.hmac.compare_digest(entered_pin, secret_pin):
                voting.clear_attempts("app")
                st.session_state["authenticated"] = True
                st.session_state["user_role"] = "admin"
                st.session_state["admin_signature"] = voting.admin_signature()
                st.session_state.pop("pin_error", None)
            elif secret_pin is None:
                raise voting.VotingError("PIN Admin non configurato nei Secrets (aggiungi [auth] admin_pin)")
            else:
                voting.failed_attempt("app")
                raise voting.VotingError("Passcode non valido")
        except voting.VotingError as error:
            st.session_state["pin_error"] = {"msg": str(error), "nonce": pin_event["nonce"]}
        st.rerun()

    # Diagnostica di connessione Google Sheets (espansa automaticamente se ci sono secrets ma la connessione fallisce)
    if storage_error and storage_source != "Google Sheets (Cloud)":
        with st.expander("⚠️ Diagnostica Connessione Google Sheets", expanded=_has_configured_secrets()):
            st.warning(f"**Dettaglio Fallback:**\n\n{storage_error}")
            if st.button("🔄 Ricarica / Riprova GSheets", key="btn_retry_gsheets_pin", use_container_width=True):
                st.cache_data.clear()
                st.rerun()


# ==============================================================================
def _build_window_banner(df_partite: pd.DataFrame, window: Optional[int]) -> str:
    """Costruisce l'etichetta contestuale con il numero e l'intervallo date delle partite globali filtrate."""
    df_w = logic.slice_recent_matches(df_partite, window=window)
    if df_w.empty:
        return ""
    n_w = len(df_w)
    tot = len(df_partite)
    d_start = str(df_w.iloc[0].get("data", "")).strip()
    d_end = str(df_w.iloc[-1].get("data", "")).strip()
    date_span = f"{d_start} → {d_end}" if (d_start and d_end and d_start != d_end) else (d_end or d_start)
    span_suffix = f" ({date_span})" if date_span else ""
    if window is None:
        return f"Storico completo: {n_w} {'partita registrata' if n_w == 1 else 'partite registrate'}{span_suffix}"
    return f"Filtro attivo: ultime {n_w} partite globali su {tot} totali{span_suffix}"


# 3. VISTA A: TABELLONE & CLASSIFICHE (GENERAL, ELO, MARCATORI, COPPIE, STRISCE)
# ==============================================================================
def view_dashboard(df_giocatori: pd.DataFrame, df_partite: pd.DataFrame, df_voti: pd.DataFrame, storage_source: str):
    st.markdown("<div class='main-title'>🏆 Tabellone & Statistiche</div>", unsafe_allow_html=True)
    st.markdown(f"<div class='sub-title'>Panoramica rendimento generale • Rating ELO dinamico • Sorgente: <b>{storage_source}</b></div>", unsafe_allow_html=True)

    # 1. Metriche Generali Superiori
    tot_partite = len(df_partite)
    tot_giocatori = len(df_giocatori)
    
    if tot_partite > 0:
        tot_gol = df_partite["gol_squadra_a"].sum() + df_partite["gol_squadra_b"].sum()
        media_gol = round(tot_gol / tot_partite, 1)
    else:
        media_gol = 0.0

    m1, m2, m3 = st.columns(3)
    m1.metric("⚽ Partite Disputate", f"{tot_partite}")
    m2.metric("👥 Giocatori Iscritti", f"{tot_giocatori}")
    m3.metric("🎯 Media Gol / Partita", f"{media_gol}")

    st.markdown("---")

    # 2. Calcolo ELO e Classifiche
    elo_ratings, elo_history = logic.calculate_elo_ratings(df_giocatori, df_partite)
    gruppo_set = set(df_giocatori[df_giocatori["in_gruppo_ristretto"] == True]["nome_completo"].dropna().tolist()) if not df_giocatori.empty and "in_gruppo_ristretto" in df_giocatori.columns else set()

    tab_classifica, tab_marcatori, tab_elo, tab_strisce, tab_coppie, tab_spotlight = st.tabs([
        "🥇 Classifica Generale",
        "⚽ Marcatori",
        "⚡ Rating ELO",
        "🔥 Strisce Vittorie",
        "🤝 Coppie & Rivali",
        "🔍 Scheda Giocatore"
    ])

    # TAB 1: CLASSIFICA GENERALE
    with tab_classifica:
        st.markdown("### 🥇 Classifica Rendimento")
        if df_giocatori.empty and df_partite.empty:
            st.info("Nessun dato disponibile. Inizia registrando la prima partita!")
        else:
            ctrl_c1, ctrl_c2 = st.columns([2.4, 1.1])
            with ctrl_c1:
                rank_window = st.radio(
                    "🔎 **Finestra Partite Globali:**",
                    options=logic.LEADERBOARD_WINDOW_OPTIONS,
                    index=0,
                    format_func=lambda w: "Tutte" if w is None else f"Ultime {w}",
                    horizontal=True,
                    key="dash_leaderboard_window_radio",
                )
            with ctrl_c2:
                rank_sort = st.selectbox(
                    "↕️ **Ordina per:**",
                    options=logic.LEADERBOARD_SORT_OPTIONS,
                    index=0,
                    key="dash_leaderboard_sort_sel",
                )

            df_rank = logic.calculate_leaderboard(
                df_giocatori,
                df_partite,
                elo_ratings,
                window=rank_window,
                sort_by=rank_sort,
            )

            if df_rank.empty:
                st.info("Nessun dato disponibile. Inizia registrando la prima partita!")
            else:
                ui_components.render_standings_table(
                    df_rank,
                    cerchia_set=gruppo_set,
                    show_cerchia_badge=True,
                    highlight_sort=rank_sort,
                    window_subtitle=_build_window_banner(df_partite, rank_window),
                    show_delta_elo=(rank_window is not None),
                )

    # TAB 2: CLASSIFICA MARCATORI
    with tab_marcatori:
        st.markdown("### ⚽ Classifica Marcatori (Soli Gol Individuali)")
        st.caption("Conteggio rigoroso dei soli gol realizzati dal singolo giocatore (esclusi gli assist).")
        df_scorers = logic.calculate_scorers(df_giocatori, df_partite)

        if df_scorers.empty or df_scorers["Gol Totali"].sum() == 0:
            st.info("Nessun gol individuale registrato finora.")
        else:
            df_sc_disp = df_scorers.copy()
            df_sc_disp["Pos."] = range(1, len(df_sc_disp) + 1)
            df_sc_disp["Cerchia"] = df_sc_disp["Giocatore"].apply(lambda x: "⭐" if x in gruppo_set else "")
            cols = ["Pos.", "Giocatore", "Cerchia", "Gol Totali", "PG", "Media Gol"]
            st.dataframe(
                df_sc_disp[cols],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Pos.": st.column_config.NumberColumn("Pos.", width="small"),
                    "Giocatore": st.column_config.TextColumn("Giocatore", width="medium"),
                    "Cerchia": st.column_config.TextColumn("Cerchia", width="small", help="⭐ Membro gruppo ristretto"),
                    "Gol Totali": st.column_config.NumberColumn("⚽ Gol Totali", help="Somma gol individuali"),
                    "PG": st.column_config.NumberColumn("Partite", help="Presenze in campo"),
                    "Media Gol": st.column_config.NumberColumn("🎯 Media Gol/Gara", help="Gol / Partite Giocate", format="%.2f"),
                }
            )

    # TAB 3: RATING ELO DINAMICO
    with tab_elo:
        st.markdown("### ⚡ Rating ELO Dinamico")
        st.caption("Punteggio iniziale: **1500**. Ricalcolato match dopo match in base al livello medio della squadra e allo scarto reti.")
        
        elo_list = [{"Giocatore": k, "ELO Attuale": v, "Differenza da 1500": round(v - 1500, 1)} for k, v in elo_ratings.items()]
        df_elo_table = pd.DataFrame(elo_list).sort_values(by="ELO Attuale", ascending=False).reset_index(drop=True)
        df_elo_table["Pos."] = range(1, len(df_elo_table) + 1)
        df_elo_table["Cerchia"] = df_elo_table["Giocatore"].apply(lambda x: "⭐" if x in gruppo_set else "")

        st.dataframe(
            df_elo_table[["Pos.", "Giocatore", "Cerchia", "ELO Attuale", "Differenza da 1500"]],
            use_container_width=True,
            hide_index=True,
            column_config={
                "Pos.": st.column_config.NumberColumn("Pos.", width="small"),
                "Giocatore": st.column_config.TextColumn("Giocatore", width="medium"),
                "Cerchia": st.column_config.TextColumn("Cerchia", width="small", help="⭐ Membro gruppo ristretto"),
                "ELO Attuale": st.column_config.NumberColumn("⚡ ELO", format="%.1f"),
                "Differenza da 1500": st.column_config.NumberColumn("Trend (+/-)", format="%+.1f"),
            }
        )

    # TAB 4: STRISCE DI VITTORIE
    with tab_strisce:
        st.markdown("### 🔥 Strisce di Vittorie Consecutive")
        st.caption("Tracciamento della striscia di vittorie attualmente aperta e del record storico personale.")
        df_streaks = logic.calculate_win_streaks(df_giocatori, df_partite)

        if df_streaks.empty:
            st.info("Nessuna serie di vittorie registrata.")
        else:
            df_st_disp = df_streaks.copy()
            df_st_disp["Pos."] = range(1, len(df_st_disp) + 1)
            st.dataframe(
                df_st_disp[["Pos.", "Giocatore", "Striscia Attuale", "Record Storico", "PG Totali"]],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Pos.": st.column_config.NumberColumn("Pos.", width="small"),
                    "Giocatore": st.column_config.TextColumn("Giocatore", width="medium"),
                    "Striscia Attuale": st.column_config.NumberColumn("🔥 Serie Aperta", help="Vittorie consecutive in corso"),
                    "Record Storico": st.column_config.NumberColumn("🏆 Record Personale", help="Miglior sequenza storica di vittorie consecutive"),
                    "PG Totali": st.column_config.NumberColumn("Partite Totali"),
                }
            )

    # TAB 5: COPPIE D'ORO & RIVALI
    with tab_coppie:
        st.markdown("### 🤝 Coppie d'Oro (Affinità Compagni)")
        st.caption("Percentuale di vittoria quando due giocatori giocano nello stesso schieramento (minimo **3 partite** insieme).")
        df_duos, df_rivals = logic.calculate_golden_duos_and_rivalries(df_partite, min_games_together=3)

        if df_duos.empty:
            st.info("Nessuna coppia ha ancora raggiunto la soglia minima di 3 partite giocate insieme.")
        else:
            df_duos_disp = df_duos.copy()
            df_duos_disp["Pos."] = range(1, len(df_duos_disp) + 1)
            df_duos_disp["% Vittoria Insieme"] = df_duos_disp["% Vittoria Insieme"].apply(lambda x: f"{x:.1f}%")
            st.dataframe(
                df_duos_disp[["Pos.", "Coppia", "PG Insieme", "V Insieme", "P Insieme", "S Insieme", "% Vittoria Insieme"]],
                use_container_width=True,
                hide_index=True
            )

        st.markdown("---")
        st.markdown("### ⚔️ Scontri Diretti (Testa a Testa)")
        st.caption("Statistiche storiche quando due giocatori si affrontano come avversari in squadre opposte.")

        if df_rivals.empty:
            st.info("Nessuno scontro diretto registrato finora.")
        else:
            lista_nomi = sorted(df_giocatori["nome_completo"].dropna().unique().tolist()) if not df_giocatori.empty else []
            if len(lista_nomi) >= 2:
                col_r1, col_r2 = st.columns(2)
                with col_r1:
                    p1_sel = st.selectbox("Giocatore 1:", options=lista_nomi, key="rival_p1_sel")
                with col_r2:
                    p2_options = [p for p in lista_nomi if p != p1_sel]
                    p2_sel = st.selectbox("Giocatore 2 (Avversario):", options=p2_options, key="rival_p2_sel")

                # Cerca confronto
                found = False
                for _, r in df_rivals.iterrows():
                    ga = r["Giocatore A"]
                    gb = r["Giocatore B"]
                    if (ga == p1_sel and gb == p2_sel) or (ga == p2_sel and gb == p1_sel):
                        found = True
                        tot_scontri = r["Scontri Diretti"]
                        v_p1 = r.get(f"Vittorie {p1_sel}", 0)
                        v_p2 = r.get(f"Vittorie {p2_sel}", 0)
                        pareggi = r["Pareggi"]

                        rc1, rc2, rc3 = st.columns(3)
                        rc1.metric(f"Vittorie {p1_sel}", f"{v_p1}")
                        rc2.metric("Pareggi", f"{pareggi}")
                        rc3.metric(f"Vittorie {p2_sel}", f"{v_p2}")
                        st.caption(f"Totale sfide da avversari: **{tot_scontri}**")
                        break

                if not found:
                    st.info(f"Nessuno scontro diretto registrato tra **{p1_sel}** e **{p2_sel}**.")

    # TAB 6: SCHEDA GIOCATORE — OVR, CONFRONTO E ANDAMENTO
    with tab_spotlight:
        st.markdown("### 🎴 Scheda Giocatore · Rating Cambo")
        st.caption("Gol e risultati · Stima prudente con pochi dati · Forma delle ultime cinque partite")
        lista_giocatori = sorted(df_giocatori["nome_completo"].dropna().unique().tolist()) if not df_giocatori.empty else []
        if not lista_giocatori:
            st.info("Nessun giocatore registrato.")
        else:
            selected_player = st.selectbox("Seleziona un giocatore:", options=lista_giocatori, key="spotlight_player_sel")
            context = ratings.build_context(df_giocatori, df_partite)
            stats = ratings.calculate_player_stats(selected_player, df_giocatori, df_partite,
                                                    elo_ratings=elo_ratings, rating_context=context)
            comparison = ratings.calculate_comparison(selected_player, df_giocatori, df_partite,
                                                        elo_ratings=elo_ratings, rating_context=context)
            rating_ui.render_player_sheet(selected_player, stats, comparison, is_cerchia=selected_player in gruppo_set)


# ==============================================================================
# 3B. VISTA: CLASSIFICA & STATISTICHE GRUPPO RISTRETTO (CERCHIA RISTRETTA)
# ==============================================================================
def view_gruppo_ristretto(
    df_giocatori: pd.DataFrame, 
    df_partite: pd.DataFrame, 
    df_voti: pd.DataFrame, 
    storage_source: str,
    is_admin: bool
):
    st.markdown("<div class='main-title'>🏆 Classifica Amici (Gruppo Ristretto)</div>", unsafe_allow_html=True)
    st.markdown(f"<div class='sub-title'>Dashboard statistica dedicata esclusivamente ai membri storici e fissi del gruppo • Sorgente: <b>{storage_source}</b></div>", unsafe_allow_html=True)

    # 1. Recupero membri gruppo ristretto
    if df_giocatori.empty or "in_gruppo_ristretto" not in df_giocatori.columns:
        gruppo_names = []
    else:
        gruppo_df = df_giocatori[df_giocatori["in_gruppo_ristretto"] == True]
        gruppo_names = sorted(gruppo_df["nome_completo"].dropna().tolist())

    # 2. Pannello di Gestione Membri (Admin Only) o Riepilogo (Viewer)
    if is_admin:
        with st.expander("⚙️ Gestione Membri Cerchia Ristretta (Solo Admin)", expanded=(len(gruppo_names) == 0)):
            st.caption("Aggiungi o rimuovi giocatori dalla Cerchia Ristretta. Il salvataggio aggiorna istantaneamente tutte le statistiche e tabelle.")
            tutti_i_nomi = sorted(df_giocatori["nome_completo"].dropna().tolist()) if not df_giocatori.empty else []
            
            selected_members = st.multiselect(
                "Seleziona i membri del Gruppo Ristretto:",
                options=tutti_i_nomi,
                default=gruppo_names,
                key="admin_gruppo_multiselect"
            )
            
            col_b1, col_b2 = st.columns([1, 3])
            with col_b1:
                if st.button("💾 Salva Membri Cerchia", type="primary", use_container_width=True, key="btn_save_cerchia_members"):
                    ids_selezionati = df_giocatori[df_giocatori["nome_completo"].isin(selected_members)]["id_giocatore"].tolist()
                    storage.update_gruppo_ristretto_members(ids_selezionati)
                    st.success("✅ Membri del gruppo ristretto aggiornati con successo!")
                    st.rerun()
            with col_b2:
                st.caption(f"Giocatori selezionati: **{len(selected_members)}** su {len(tutti_i_nomi)} registrati.")
    else:
        with st.expander(f"👥 Membri Attivi della Cerchia Ristretta ({len(gruppo_names)})", expanded=False):
            if gruppo_names:
                pills_html = " ".join([f"<span class='badge-circle'>⭐ {n}</span>" for n in gruppo_names])
                st.markdown(pills_html, unsafe_allow_html=True)
            else:
                st.info("ℹ️ Nessun membro attualmente assegnato alla cerchia ristretta. La configurazione è riservata all'Amministratore.")

    if not gruppo_names:
        st.warning("⚠️ Nessun giocatore fa attualmente parte del Gruppo Ristretto. " + 
                   ("Usa il pannello amministratore sopra per selezionare i membri." if is_admin else "In attesa di configurazione da parte dell'Amministratore."))
        return

    # 3. Toggle Filtro Partite (Tutte le partite con membri vs Solo 100% cerchia)
    st.markdown("<br>", unsafe_allow_html=True)
    opzione_filtro = st.radio(
        "📐 **Modalità Calcolo Statistiche:**",
        options=[
            "🌐 Tutte le partite disputate dai membri (anche in presenza di esterni)",
            "🔒 Solo partite 100% Cerchia Ristretta (entrambi i team composti solo da membri)"
        ],
        index=0,
        horizontal=True,
        key="radio_filtro_partite_gruppo"
    )

    is_strict = ("Solo partite 100%" in opzione_filtro)
    if is_strict:
        df_partite_calc = logic.filter_internal_matches(df_partite, gruppo_names, strict=True)
    else:
        df_partite_calc = df_partite.copy()

    # 4. Metriche Principali Cerchia
    tot_partite_cerchia = len(df_partite_calc)
    tot_membri_cerchia = len(gruppo_names)

    if tot_partite_cerchia > 0:
        tot_gol_c = df_partite_calc["gol_squadra_a"].sum() + df_partite_calc["gol_squadra_b"].sum()
        media_gol_c = round(tot_gol_c / tot_partite_cerchia, 1)
    else:
        media_gol_c = 0.0

    # Calcolo ELO e Statistiche Filtrate
    elo_ratings_c, elo_history_c = logic.calculate_elo_ratings(df_giocatori, df_partite_calc, giocatori_filtrati=gruppo_names)
    elo_medio = round(sum(elo_ratings_c.values()) / len(elo_ratings_c), 1) if elo_ratings_c else 1500.0

    mc1, mc2, mc3, mc4 = st.columns(4)
    mc1.metric("⭐ Membri Cerchia", f"{tot_membri_cerchia}")
    mc2.metric("⚽ Partite Valide", f"{tot_partite_cerchia}")
    mc3.metric("🎯 Media Gol / Match", f"{media_gol_c}")
    mc4.metric("⚡ ELO Medio Cerchia", f"{elo_medio}")

    st.markdown("---")

    # 5. Tabs Statistiche Ristrette
    tab_cl_g, tab_marc_g, tab_elo_g, tab_str_g, tab_coppie_g, tab_spot_g = st.tabs([
        "🥇 Classifica Rendimento",
        "⚽ Marcatori Cerchia",
        "⚡ Rating ELO Amici",
        "🔥 Strisce Vittorie",
        "🤝 Coppie & Rivali",
        "🔍 Scheda Membro & Sfide"
    ])

    # TAB 1: CLASSIFICA GENERALE CERCHIA
    with tab_cl_g:
        st.markdown("### 🥇 Classifica Rendimento (Cerchia Ristretta)")
        st.caption("Classifica calcolata esclusivamente sui membri del gruppo ristretto.")
        ctrl_g1, ctrl_g2 = st.columns([2.4, 1.1])
        with ctrl_g1:
            rank_g_window = st.radio(
                "🔎 **Finestra Partite Globali:**",
                options=logic.LEADERBOARD_WINDOW_OPTIONS,
                index=0,
                format_func=lambda w: "Tutte" if w is None else f"Ultime {w}",
                horizontal=True,
                key="cerchia_leaderboard_window_radio",
            )
        with ctrl_g2:
            rank_g_sort = st.selectbox(
                "↕️ **Ordina per:**",
                options=logic.LEADERBOARD_SORT_OPTIONS,
                index=0,
                key="cerchia_leaderboard_sort_sel",
            )

        df_rank_g = logic.calculate_leaderboard(
            df_giocatori,
            df_partite_calc,
            elo_ratings_c,
            giocatori_filtrati=gruppo_names,
            window=rank_g_window,
            sort_by=rank_g_sort,
        )

        if df_rank_g.empty:
            st.info("Nessuna statistica disponibile per i criteri selezionati.")
        else:
            ui_components.render_standings_table(
                df_rank_g,
                cerchia_set=set(gruppo_names),
                show_cerchia_badge=True,
                highlight_sort=rank_g_sort,
                window_subtitle=_build_window_banner(df_partite_calc, rank_g_window),
                show_delta_elo=(rank_g_window is not None),
            )

    # TAB 2: MARCATORI CERCHIA
    with tab_marc_g:
        st.markdown("### ⚽ Classifica Marcatori (Cerchia Ristretta)")
        st.caption("Soli gol individuali realizzati dai membri storici del gruppo.")
        df_scorers_g = logic.calculate_scorers(df_giocatori, df_partite_calc, giocatori_filtrati=gruppo_names)

        if df_scorers_g.empty or df_scorers_g["Gol Totali"].sum() == 0:
            st.info("Nessun gol registrato finora per i membri del gruppo ristretto.")
        else:
            df_sc_disp_g = df_scorers_g.copy()
            df_sc_disp_g["Pos."] = range(1, len(df_sc_disp_g) + 1)
            cols = ["Pos.", "Giocatore", "Gol Totali", "PG", "Media Gol"]
            st.dataframe(
                df_sc_disp_g[cols],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Pos.": st.column_config.NumberColumn("Pos.", width="small"),
                    "Giocatore": st.column_config.TextColumn("Giocatore ⭐", width="medium"),
                    "Gol Totali": st.column_config.NumberColumn("⚽ Gol Totali"),
                    "PG": st.column_config.NumberColumn("Presenze"),
                    "Media Gol": st.column_config.NumberColumn("🎯 Media Gol/Gara", format="%.2f"),
                }
            )

    # TAB 3: RATING ELO CERCHIA
    with tab_elo_g:
        st.markdown("### ⚡ Rating ELO Dinamico (Cerchia Ristretta)")
        st.caption("Punteggio ELO ricalcolato per i membri del gruppo ristretto.")

        elo_list_g = [{"Giocatore": k, "ELO Attuale": v, "Differenza da 1500": round(v - 1500, 1)} for k, v in elo_ratings_c.items()]
        df_elo_table_g = pd.DataFrame(elo_list_g).sort_values(by="ELO Attuale", ascending=False).reset_index(drop=True)
        
        if not df_elo_table_g.empty:
            df_elo_table_g["Pos."] = range(1, len(df_elo_table_g) + 1)
            st.dataframe(
                df_elo_table_g[["Pos.", "Giocatore", "ELO Attuale", "Differenza da 1500"]],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Pos.": st.column_config.NumberColumn("Pos.", width="small"),
                    "Giocatore": st.column_config.TextColumn("Giocatore ⭐", width="medium"),
                    "ELO Attuale": st.column_config.NumberColumn("⚡ ELO", format="%.1f"),
                    "Differenza da 1500": st.column_config.NumberColumn("Trend (+/-)", format="%+.1f"),
                }
            )
        else:
            st.info("Nessun dato ELO disponibile.")

    # TAB 4: STRISCE VITTORIE
    with tab_str_g:
        st.markdown("### 🔥 Strisce di Vittorie Consecutive (Cerchia Ristretta)")
        st.caption("Serie aperta di vittorie e record personale dei membri abilitati.")
        df_streaks_g = logic.calculate_win_streaks(df_giocatori, df_partite_calc, giocatori_filtrati=gruppo_names)

        if df_streaks_g.empty:
            st.info("Nessuna serie registrata.")
        else:
            df_st_disp_g = df_streaks_g.copy()
            df_st_disp_g["Pos."] = range(1, len(df_st_disp_g) + 1)
            st.dataframe(
                df_st_disp_g[["Pos.", "Giocatore", "Striscia Attuale", "Record Storico", "PG Totali"]],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Pos.": st.column_config.NumberColumn("Pos.", width="small"),
                    "Giocatore": st.column_config.TextColumn("Giocatore ⭐", width="medium"),
                    "Striscia Attuale": st.column_config.NumberColumn("🔥 Serie Aperta"),
                    "Record Storico": st.column_config.NumberColumn("🏆 Record Personale"),
                    "PG Totali": st.column_config.NumberColumn("Partite Totali"),
                }
            )

    # TAB 5: COPPIE & RIVALI CERCHIA
    with tab_coppie_g:
        st.markdown("### 🤝 Coppie d'Oro tra Membri del Gruppo")
        st.caption("Percentuale di vittoria quando due membri del gruppo giocano nella stessa squadra (minimo 2 partite insieme).")
        df_duos_g, df_rivals_g = logic.calculate_golden_duos_and_rivalries(df_partite_calc, min_games_together=2, giocatori_filtrati=gruppo_names)

        if df_duos_g.empty:
            st.info("Nessuna coppia del gruppo ha ancora raggiunto la soglia minima di 2 partite insieme.")
        else:
            df_duos_disp_g = df_duos_g.copy()
            df_duos_disp_g["Pos."] = range(1, len(df_duos_disp_g) + 1)
            df_duos_disp_g["% Vittoria Insieme"] = df_duos_disp_g["% Vittoria Insieme"].apply(lambda x: f"{x:.1f}%")
            st.dataframe(
                df_duos_disp_g[["Pos.", "Coppia", "PG Insieme", "V Insieme", "P Insieme", "S Insieme", "% Vittoria Insieme"]],
                use_container_width=True,
                hide_index=True
            )

        st.markdown("---")
        st.markdown("### ⚔️ Scontri Diretti tra Membri (Testa a Testa)")
        st.caption("Statistiche storiche quando due membri del gruppo si affrontano da avversari.")

        if df_rivals_g.empty:
            st.info("Nessuno scontro diretto registrato tra i membri della cerchia.")
        else:
            if len(gruppo_names) >= 2:
                col_gr1, col_gr2 = st.columns(2)
                with col_gr1:
                    p1_g = st.selectbox("Membro 1:", options=gruppo_names, key="rival_g_p1_sel")
                with col_gr2:
                    p2_g_opts = [p for p in gruppo_names if p != p1_g]
                    p2_g = st.selectbox("Membro 2 (Avversario):", options=p2_g_opts, key="rival_g_p2_sel")

                found_g = False
                for _, r in df_rivals_g.iterrows():
                    ga = r["Giocatore A"]
                    gb = r["Giocatore B"]
                    if (ga == p1_g and gb == p2_g) or (ga == p2_g and gb == p1_g):
                        found_g = True
                        tot_sc = r["Scontri Diretti"]
                        v_1 = r.get(f"Vittorie {p1_g}", 0)
                        v_2 = r.get(f"Vittorie {p2_g}", 0)
                        pari = r["Pareggi"]

                        rc1, rc2, rc3 = st.columns(3)
                        rc1.metric(f"Vittorie {p1_g}", f"{v_1}")
                        rc2.metric("Pareggi", f"{pari}")
                        rc3.metric(f"Vittorie {p2_g}", f"{v_2}")
                        st.caption(f"Totale sfide da avversari: **{tot_sc}**")
                        break

                if not found_g:
                    st.info(f"Nessuno scontro diretto registrato tra **{p1_g}** e **{p2_g}**.")

    # TAB 6: SCHEDA MEMBRO — FILTRO LOCALE, FORZA PREPARTITA DELL'ARCHIVIO COMPLETO
    with tab_spot_g:
        st.markdown("### 🎴 Scheda Membro Cerchia · Rating Cambo")
        st.caption("Gol e risultati · Stima prudente con pochi dati · Forma delle ultime cinque partite")
        selected_member = st.selectbox("Seleziona un membro del gruppo:", options=gruppo_names, key="spotlight_member_sel")
        if selected_member:
            context = ratings.build_context(df_giocatori, df_partite)
            stats = ratings.calculate_player_stats(selected_member, df_giocatori, df_partite_calc,
                                                    elo_ratings=elo_ratings_c, giocatori_filtrati=gruppo_names, rating_context=context)
            comparison = ratings.calculate_comparison(selected_member, df_giocatori, df_partite_calc,
                                                        elo_ratings=elo_ratings_c, giocatori_filtrati=gruppo_names, rating_context=context)
            rating_ui.render_player_sheet(selected_member, stats, comparison, is_cerchia=True)


# ==============================================================================
# 4. VISTA B: GENERATORE AUTOMATICO SQUADRE EQUILIBRATE
# ==============================================================================
def _clamp_multiselect_state(key: str, valid_options: list, max_count: int) -> None:
    """Tronca la selezione salvata in session_state quando max_selections scende dopo un cambio formato."""
    if key in st.session_state and isinstance(st.session_state[key], list):
        valid_set = set(valid_options)
        cleaned = [item for item in st.session_state[key] if item in valid_set][:max_count]
        if cleaned != st.session_state[key]:
            st.session_state[key] = cleaned


def view_generatore_squadre(
    df_giocatori: pd.DataFrame,
    df_partite: pd.DataFrame,
    is_admin: bool,
    df_voti: pd.DataFrame = None
):
    st.markdown("<div class='main-title'>⚖️ Generatore Automatico Squadre Equilibrate</div>", unsafe_allow_html=True)
    st.markdown("<div class='sub-title'>Seleziona il formato e i giocatori per generare due squadre equilibrate con l'algoritmo ELO</div>", unsafe_allow_html=True)

    if not is_admin:
        st.info("🔒 **Accesso Riservato:** La generazione delle formazioni equilibrate è riservata all'**Amministratore**.")
        return

    team_size = st.selectbox(
        "📐 Formato Partita:",
        options=logic.SUPPORTED_TEAM_SIZES,
        index=logic.SUPPORTED_TEAM_SIZES.index(logic.DEFAULT_TEAM_SIZE),
        format_func=lambda n: f"{n} vs {n} ({2 * n} giocatori)",
        key="generator_team_size_select",
    )
    required_players = 2 * team_size

    lista_tutti_giocatori = sorted(df_giocatori["nome_completo"].dropna().unique().tolist()) if not df_giocatori.empty else []
    if len(lista_tutti_giocatori) < required_players:
        st.info(f"Servono almeno {required_players} giocatori nell'anagrafica per generare le squadre {team_size} vs {team_size} (disponibili: {len(lista_tutti_giocatori)}).")
        return

    num_combos = math.comb(required_players - 1, team_size - 1)
    combos_str = f"{num_combos:,}".replace(",", ".")
    st.caption(f"L'algoritmo combinatorio analizza tutte le {combos_str} possibili suddivisioni dei {required_players} giocatori selezionati per minimizzare lo scarto di forza ELO tra le due squadre.")

    _clamp_multiselect_state("generator_ten_select", lista_tutti_giocatori, required_players)
    selected_players = st.multiselect(
        f"Seleziona {required_players} giocatori:",
        options=lista_tutti_giocatori,
        max_selections=required_players,
        key="generator_ten_select"
    )
    st.caption(f"Giocatori selezionati: {len(selected_players)}/{required_players}")

    # Invalida le formazioni quando cambia la selezione o il formato.
    previous = st.session_state.get("last_balanced")
    if previous and (
        set(previous["team_a"] + previous["team_b"]) != set(selected_players)
        or len(previous["team_a"]) != team_size
    ):
        st.session_state.pop("last_balanced", None)

    if st.button("⚡ Genera Formazioni Equilibrate", type="primary", use_container_width=True):
        if len(selected_players) != required_players:
            st.error(f"❌ Devi selezionare esattamente {required_players} giocatori per il formato {team_size} vs {team_size} (attualmente selezionati: {len(selected_players)}).")
        else:
            elo_ratings, _ = logic.calculate_elo_ratings(df_giocatori, df_partite)
            balanced = logic.balance_teams(selected_players, elo_ratings, team_size=team_size)
            if "error" in balanced:
                st.error(f"❌ {balanced['error']}")
            else:
                st.session_state["last_balanced"] = balanced

    if "last_balanced" in st.session_state and st.session_state["last_balanced"]:
        res = st.session_state["last_balanced"]
        elo_ratings, _ = logic.calculate_elo_ratings(df_giocatori, df_partite)
        
        st.markdown("#### 📋 Schieramento Tattico 2D & Bilanciamento Ottimale")
        
        # Rendering Campo da Calcio 2D
        context = ratings.build_context(df_giocatori, df_partite, df_voti)
        player_ovrs = {name: ratings.calculate_player_stats(name, df_giocatori, df_partite, df_voti, elo_ratings, rating_context=context, include_history=False)["ovr"]
                       for name in res["team_a"] + res["team_b"]}
        ui_components.render_tactical_pitch(res["team_a"], res["team_b"], elo_ratings, player_ovrs=player_ovrs)
        st.caption("I numeri sul campo sono gli OVR delle carte. Il bilanciamento delle squadre usa l'ELO.")
        
        b_col1, b_col2 = st.columns(2)
        with b_col1:
            ui_components.render_html(f"""
            <div class="glass-card" style="border-top: 4px solid #FFD700;">
                <h4 style="color: #FFD700; margin-top: 0;">🟨 Squadra A</h4>
                <p><b>ELO Medio:</b> {res['elo_avg_a']} | <b>Totale:</b> {res['elo_sum_a']}</p>
                <ul>
                    {''.join([f"<li><b>{p}</b> (ELO: {res['ratings_detail_a'].get(p, 1500)})</li>" for p in res['team_a']])}
                </ul>
            </div>
            """)

        with b_col2:
            ui_components.render_html(f"""
            <div class="glass-card" style="border-top: 4px solid #00E5FF;">
                <h4 style="color: #00E5FF; margin-top: 0;">🟦 Squadra B</h4>
                <p><b>ELO Medio:</b> {res['elo_avg_b']} | <b>Totale:</b> {res['elo_sum_b']}</p>
                <ul>
                    {''.join([f"<li><b>{p}</b> (ELO: {res['ratings_detail_b'].get(p, 1500)})</li>" for p in res['team_b']])}
                </ul>
            </div>
            """)

        st.info(f"⚖️ **Differenza ELO Totale:** {res['diff_elo']} punti (Diff. media per giocatore: {res['diff_avg_elo']} pt)")

        if st.button("🚀 Trasferisci formazioni per Registrare la Partita", use_container_width=True):
            st.session_state["prefill_team_a"] = res["team_a"]
            st.session_state["prefill_team_b"] = res["team_b"]
            st.session_state["prefill_team_size"] = len(res["team_a"])
            st.session_state.pop("add_match_team_size", None)
            st.session_state.pop("multiselect_sq_a", None)
            st.session_state.pop("multiselect_sq_b", None)
            st.session_state["nav_target"] = "➕ Aggiungi Nuova Partita"
            st.success("Formazioni pronte! Spostati nella sezione 'Aggiungi Nuova Partita'.")
            st.rerun()



# ==============================================================================
# 5. VISTA C: STATI DI FORMA, MOMENTUM & STRISCE ATTIVE
# ==============================================================================
def view_stati_di_forma(
    df_giocatori: pd.DataFrame,
    df_partite: pd.DataFrame,
    storage_source: str,
):
    st.markdown("<div class='main-title'>🔥 Stati di Forma & Momentum</div>", unsafe_allow_html=True)
    st.markdown(
        f"<div class='sub-title'>Chi è On Fire e chi è Sotto Tono • Indice Forma 0–100, Frecce Momentum e Trend ELO • Sorgente: <b>{storage_source}</b></div>",
        unsafe_allow_html=True,
    )

    if df_partite is None or df_partite.empty:
        st.info("Nessuna partita registrata finora. Registra la prima sfida per sbloccare gli Stati di Forma!")
        return

    gruppo_names = (
        sorted(df_giocatori[df_giocatori["in_gruppo_ristretto"] == True]["nome_completo"].dropna().tolist())
        if (not df_giocatori.empty and "in_gruppo_ristretto" in df_giocatori.columns)
        else []
    )

    # Barra Filtri Rapidi: Finestra (3, 5, 10, 15, 20, 25, Tutti) + Ambito Giocatori
    f_col1, f_col2 = st.columns([2.2, 1.3])
    with f_col1:
        selected_window = st.radio(
            "🔎 **Finestra Partite Analizzate:**",
            options=logic.FORM_WINDOW_OPTIONS,
            index=logic.FORM_WINDOW_OPTIONS.index(logic.DEFAULT_FORM_WINDOW),
            format_func=lambda w: "Tutti" if w is None else f"Ultime {w}",
            horizontal=True,
            key="form_window_filter_radio",
        )
    with f_col2:
        scope_choice = st.radio(
            "👥 **Ambito Giocatori:**",
            options=["🌐 Tutti i giocatori", "⭐ Solo Cerchia Ristretta"],
            index=0,
            horizontal=True,
            key="form_scope_filter_radio",
        )

    only_cerchia = "Solo Cerchia" in scope_choice
    if only_cerchia and not gruppo_names:
        st.warning("⚠️ Nessun membro assegnato alla Cerchia Ristretta. Seleziona 'Tutti i giocatori' o configura i membri.")
        return

    filter_players = gruppo_names if only_cerchia else None
    analysis = logic.calculate_form_analysis(
        df_giocatori,
        df_partite,
        window=selected_window,
        giocatori_filtrati=filter_players,
        min_games_podium=2,
    )

    df_form = analysis["table"]
    if df_form.empty:
        st.info("Nessuna presenza registrata per i giocatori selezionati.")
        return

    w_count = analysis.get("window_matches_count", len(df_partite))
    window_label = (
        f"tutte le {w_count} partite globali"
        if selected_window is None
        else f"le ultime {w_count} partite globali"
    )
    min_g = analysis["effective_min_games"]
    podium_subtitle = f"Finestra globale: {window_label} (min. {min_g} {'presenza' if min_g == 1 else 'presenze'} per il podio)"

    top_hot = analysis["top_on_fire"]
    top_cold = analysis["top_cold"]
    awards = analysis["awards"]

    # Riga KPI Sintetici
    k1, k2, k3, k4 = st.columns(4)
    if top_hot:
        k1.metric("🔥 Più in Forma", top_hot[0]["Giocatore"], delta=f"Indice {top_hot[0]['Indice Forma']:.1f}")
    else:
        k1.metric("🔥 Più in Forma", "—")

    if top_cold:
        k2.metric(
            "🧊 Più Sotto Tono",
            top_cold[0]["Giocatore"],
            delta=f"Indice {top_cold[0]['Indice Forma']:.1f}",
            delta_color="off",
        )
    else:
        k2.metric("🧊 Più Sotto Tono", "—")

    best_elo = awards.get("best_elo_gain")
    if best_elo:
        k3.metric("🚀 Miglior Δ ELO", best_elo["Giocatore"], delta=f"{best_elo['Delta ELO']:+.1f} pt")
    else:
        k3.metric("🚀 Miglior Δ ELO", "—")

    best_win = awards.get("best_win_streak")
    if best_win:
        k4.metric("⚡ Striscia Vincente", best_win["Giocatore"], delta=f"{best_win['Serie Vittorie']} vittorie di fila")
    else:
        k4.metric("⚡ Striscia Vincente", "Nessuna aperta")

    st.markdown("<br>", unsafe_allow_html=True)

    # Doppio Podio Hero Cards: On Fire vs Sotto Tono
    col_podium_hot, col_podium_cold = st.columns(2)
    with col_podium_hot:
        ui_components.render_form_podium_column(
            title="🔥 TOP 3 PIÙ IN FORMA (ON FIRE)",
            subtitle=podium_subtitle,
            players_data=top_hot,
            theme="hot",
        )
    with col_podium_cold:
        ui_components.render_form_podium_column(
            title="🧊 TOP 3 MENO IN FORMA (SOTTO TONO)",
            subtitle=podium_subtitle,
            players_data=top_cold,
            theme="cold",
        )

    st.markdown("---")

    tab_tabellone, tab_strisce_attive, tab_trend_elo = st.tabs([
        "📊 Tabellone Forma Completo",
        "⚡ Strisce Aperte & Primati",
        "📈 Confronto Trend ELO",
    ])

    # TAB 1: TABELLONE FORMA COMPLETO
    with tab_tabellone:
        st.markdown("### 📊 Classifica Completa Stato di Forma")
        st.caption(
            f"Calcolata su **{window_label}** del gruppo (non sulle singole presenze personali). "
            f"Gli esiti vanno da sinistra (meno recente) a destra (più recente); **⚪—** indica assenza."
        )

        df_disp = df_form.copy()
        df_disp["Pos."] = range(1, len(df_disp) + 1)
        df_disp["% Vitt. Periodo"] = df_disp["% Vitt. Periodo"].apply(lambda v: f"{v:.1f}%")
        df_disp["% Vitt. Storica"] = df_disp["% Vitt. Storica"].apply(lambda v: f"{v:.1f}%")

        display_cols = [
            "Pos.", "Giocatore", "Stato", "Indice Forma", "Presenze", "Ultime Gare",
            "V", "P", "S", "Punti Periodo", "Media Punti Periodo",
            "% Vitt. Periodo", "% Vitt. Storica", "Delta ELO", "Diff. Reti", "Gol Periodo",
        ]
        st.dataframe(
            df_disp[display_cols],
            use_container_width=True,
            hide_index=True,
            column_config={
                "Pos.": st.column_config.NumberColumn("Pos.", width="small"),
                "Giocatore": st.column_config.TextColumn("Giocatore", width="medium"),
                "Stato": st.column_config.TextColumn("Momentum", width="medium", help="Stato attuale sulla finestra globale (👻 Assente se 0 presenze nella finestra)"),
                "Indice Forma": st.column_config.NumberColumn("Indice Forma 🔥", format="%.1f", help="Scala 0–100 pesata sulla finestra globale e smorzata in proporzione alle presenze (PG/Finestra)"),
                "Presenze": st.column_config.TextColumn("Presenze", width="small", help="Partite giocate / Partite globali nella finestra"),
                "Ultime Gare": st.column_config.TextColumn("Sequenza Globale", width="medium", help="Dalla meno recente (sinistra) alla più recente (destra); ⚪— = assente"),
                "V": st.column_config.NumberColumn("V"),
                "P": st.column_config.NumberColumn("P"),
                "S": st.column_config.NumberColumn("S"),
                "Punti Periodo": st.column_config.NumberColumn("Punti", help="3 per V, 1 per P, 0 per S nella finestra globale"),
                "Media Punti Periodo": st.column_config.NumberColumn("Media Pt", format="%.2f", help="Punti / Presenze nella finestra globale"),
                "% Vitt. Periodo": st.column_config.TextColumn("% Vitt. Finestra"),
                "% Vitt. Storica": st.column_config.TextColumn("% Vitt. Totale", help="Percentuale vittorie complessiva in carriera"),
                "Delta ELO": st.column_config.NumberColumn("Δ ELO ⚡", format="%+.1f", help="Guadagno o perdita ELO nella finestra globale selezionata"),
                "Diff. Reti": st.column_config.NumberColumn("DR Squadra", format="%+d", help="Differenza reti accumulata dalla propria squadra nel periodo"),
                "Gol Periodo": st.column_config.NumberColumn("⚽ Gol", help="Gol individuali segnati nelle gare con marcatori registrati"),
            },
        )

        with st.expander("ℹ️ Come funziona l'Indice di Forma (0–100) sulla Finestra Globale"):
            st.write(
                "- **Finestra Globale Uguale per Tutti:** Il filtro `Ultime N` considera le ultime `N` partite disputate **dal gruppo in generale**. Chi non era presente vede `⚪—` in quella giornata (non vengono ripescate sue vecchie partite).\n"
                "- **55% Punti Pesati sul Calendario Globale:** Vittoria = 3 pt, Pareggio = 1 pt, Sconfitta = 0 pt, con peso maggiore alle gare più vicine a oggi.\n"
                "- **30% Momentum Δ ELO & 15% Impatto Reti/Gol:** Premiano le vittorie contro squadre forti, lo scarto reti e i gol realizzati.\n"
                "- **Impatto delle Assenze:** L'Indice di Forma viene smorzato verso il valore neutro (`50`) in proporzione alle presenze effettive (`PG / N`), mentre chi ha `0` presenze nella finestra risulta `👻 Assente`. Anche le strisce aperte si interrompono in caso di assenza."
            )

    # TAB 2: STRISCE APERTE & PRIMATI DEL MOMENTO
    with tab_strisce_attive:
        st.markdown("### ⚡ Strisce Attive & Primati nella Finestra")
        st.caption("Le strisce aperte riflettono la serie consecutiva attualmente in corso fino all'ultima partita giocata.")

        aw_col1, aw_col2 = st.columns(2)
        with aw_col1:
            if awards.get("best_win_streak"):
                r = awards["best_win_streak"]
                ui_components.render_form_award_card(
                    "🔥", "Striscia Vittorie Aperta", r["Giocatore"],
                    f"{r['Serie Vittorie']} vittorie consecutive",
                    f"Indice Forma {r['Indice Forma']:.1f} · ELO attuale {r['ELO Attuale']:.1f}",
                    accent_color="#00E676",
                )
            if awards.get("best_unbeaten_streak"):
                r = awards["best_unbeaten_streak"]
                ui_components.render_form_award_card(
                    "🛡️", "Serie d'Imbattibilità Aperta", r["Giocatore"],
                    f"{r['Imbattibilita']} gare senza sconfitte",
                    f"Vittorie o pareggi consecutivi attualmente aperti",
                    accent_color="#00E5FF",
                )
            if awards.get("best_elo_gain"):
                r = awards["best_elo_gain"]
                ui_components.render_form_award_card(
                    "🚀", "Maggior Balzo ELO nel Periodo", r["Giocatore"],
                    f"{r['Delta ELO']:+.1f} pt ELO",
                    f"Su {r['PG Periodo']} gare nella finestra · ELO attuale {r['ELO Attuale']:.1f}",
                    accent_color="#FFD700",
                )
            if awards.get("hot_scorer"):
                r = awards["hot_scorer"]
                ui_components.render_form_award_card(
                    "⚽", "Bomber del Momento", r["Giocatore"],
                    f"{r['Gol Periodo']} gol nel periodo",
                    f"Realizzati in {r['Gare Gol Note']} gare con marcatori registrati",
                    accent_color="#C084FC",
                )

        with aw_col2:
            if awards.get("worst_loss_streak"):
                r = awards["worst_loss_streak"]
                ui_components.render_form_award_card(
                    "📉", "Striscia Sconfitte Aperta", r["Giocatore"],
                    f"{r['Serie Sconfitte']} sconfitte consecutive",
                    f"Indice Forma {r['Indice Forma']:.1f} · Δ ELO periodo {r['Delta ELO']:+.1f}",
                    accent_color="#FF3D71",
                )
            if awards.get("worst_winless_streak"):
                r = awards["worst_winless_streak"]
                ui_components.render_form_award_card(
                    "🧊", "Digiuno di Vittorie Aperto", r["Giocatore"],
                    f"{r['Digiuno Vittorie']} gare senza vittoria",
                    f"Pareggi o sconfitte consecutive in corso",
                    accent_color="#FB923C",
                )
            if awards.get("worst_elo_drop"):
                r = awards["worst_elo_drop"]
                ui_components.render_form_award_card(
                    "🔻", "Maggior Calo ELO nel Periodo", r["Giocatore"],
                    f"{r['Delta ELO']:+.1f} pt ELO",
                    f"Su {r['PG Periodo']} gare nella finestra · ELO attuale {r['ELO Attuale']:.1f}",
                    accent_color="#F43F5E",
                )

    # TAB 3: GRAFICO CONFRONTO TREND ELO
    with tab_trend_elo:
        st.markdown("### 📈 Evoluzione & Confronto Trend ELO")
        st.caption(f"Confronta la traiettoria ELO partita per partita su {window_label} (il punto 'Base' indica l'ELO subito prima della finestra).")

        all_active_names = df_form["Giocatore"].tolist()
        default_chart_names = []
        for candidate in [r["Giocatore"] for r in top_hot[:2]] + [r["Giocatore"] for r in top_cold[:2]]:
            if candidate in all_active_names and candidate not in default_chart_names:
                default_chart_names.append(candidate)
        if not default_chart_names:
            default_chart_names = all_active_names[: min(4, len(all_active_names))]

        _clamp_multiselect_state("form_elo_chart_players", all_active_names, 8)
        chosen_players = st.multiselect(
            "Seleziona fino a 8 giocatori da confrontare:",
            options=all_active_names,
            default=default_chart_names,
            max_selections=8,
            key="form_elo_chart_players",
        )
        ui_components.render_elo_momentum_chart(analysis["elo_history"], chosen_players)


# ==============================================================================
# 6. VISTA D: AGGIUNGI NUOVA PARTITA (ADMIN ONLY)
# ==============================================================================
def view_add_match(
    df_giocatori: pd.DataFrame, 
    df_partite: pd.DataFrame, 
    is_admin: bool
):
    st.markdown("<div class='main-title'>➕ Registra Nuova Partita</div>", unsafe_allow_html=True)
    st.markdown("<div class='sub-title'>Inserisci data, formato partita, formazioni e gol individuali per i marcatori</div>", unsafe_allow_html=True)

    if not is_admin:
        st.warning("🔒 **Accesso Riservato:** Questa operazione è riservata all'Amministratore.")
        return

    lista_giocatori = sorted(df_giocatori["nome_completo"].dropna().unique().tolist()) if not df_giocatori.empty else []

    prefill_size = int(st.session_state.get("prefill_team_size", logic.DEFAULT_TEAM_SIZE))
    size_options = sorted(set(logic.SUPPORTED_TEAM_SIZES + [prefill_size]))

    d_col1, d_col2 = st.columns(2)
    with d_col1:
        data_partita = st.date_input("📅 Data Partita", value=date.today())
    with d_col2:
        team_size = st.selectbox(
            "📐 Formato Partita",
            options=size_options,
            index=size_options.index(prefill_size),
            format_func=lambda n: f"{n} vs {n} ({2 * n} giocatori)",
            key="add_match_team_size",
        )

    required_players = 2 * team_size
    if len(lista_giocatori) < required_players:
        st.warning(f"⚠️ Servono almeno {required_players} giocatori registrati nell'anagrafica per creare una partita {team_size} vs {team_size}. Attualmente disponibili: **{len(lista_giocatori)}**.")
        st.info("👉 Seleziona un formato più piccolo sopra oppure vai nella sezione **'👤 Anagrafica Giocatori'** per iscrivere nuovi amici.")
        return

    # Prefill da Generatore Squadre se presente
    prefill_a = st.session_state.get("prefill_team_a", [])
    prefill_b = st.session_state.get("prefill_team_b", [])

    # Filtra solo quelli effettivamente esistenti in lista_giocatori
    valid_prefill_a = [p for p in prefill_a if p in lista_giocatori][:team_size]
    valid_prefill_b = [p for p in prefill_b if p in lista_giocatori][:team_size]

    _clamp_multiselect_state("multiselect_sq_a", lista_giocatori, team_size)
    _clamp_multiselect_state("multiselect_sq_b", lista_giocatori, team_size)

    st.markdown("---")
    st.markdown(f"#### 👥 Formazioni (Esattamente {team_size} giocatori per squadra)")
    
    f_col1, f_col2 = st.columns(2)
    with f_col1:
        st.markdown("##### 🟦 Squadra A")
        sq_a = st.multiselect(
            f"Seleziona i {team_size} giocatori di Squadra A:",
            options=lista_giocatori,
            default=valid_prefill_a,
            max_selections=team_size,
            key="multiselect_sq_a",
            help=f"Seleziona esattamente {team_size} giocatori"
        )
        st.caption(f"Selezionati: {len(sq_a)}/{team_size}")
        
    with f_col2:
        st.markdown("##### 🟥 Squadra B")
        sq_b = st.multiselect(
            f"Seleziona i {team_size} giocatori di Squadra B:",
            options=lista_giocatori,
            default=valid_prefill_b,
            max_selections=team_size,
            key="multiselect_sq_b",
            help=f"Seleziona esattamente {team_size} giocatori"
        )
        st.caption(f"Selezionati: {len(sq_b)}/{team_size}")

    st.markdown("---")
    st.markdown("#### ⚽ Risultato Finale & Marcatori Individuali")

    r_col1, r_col2 = st.columns(2)
    with r_col1:
        gol_a = st.number_input("Gol Totali Squadra A 🟦", min_value=0, max_value=50, value=0, step=1, key="gol_tot_a")
    with r_col2:
        gol_b = st.number_input("Gol Totali Squadra B 🟥", min_value=0, max_value=50, value=0, step=1, key="gol_tot_b")

    # Inserimento Marcatori Individuali
    marcatori_dict = {}
    registra_marcatori = st.toggle(
        "Registra i marcatori",
        value=True,
        key="registra_marcatori_nuova",
        help="Disattiva per inserire la gara con il solo risultato, senza i gol dei singoli giocatori.",
    )
    if not registra_marcatori:
        st.caption("Gara con solo risultato: non entra nelle medie gol di classifica marcatori e OVR.")
    if registra_marcatori and len(sq_a) == team_size and len(sq_b) == team_size:
        st.markdown("##### 🎯 Dettaglio Gol per Giocatore:")
        col_m_a, col_m_b = st.columns(2)
        with col_m_a:
            st.markdown("###### Gol Giocatori Squadra A:")
            for p in sq_a:
                marcatori_dict[p] = st.number_input(f"Gol di {p}", min_value=0, max_value=30, value=0, step=1, key=f"goals_a_{p}")

        with col_m_b:
            st.markdown("###### Gol Giocatori Squadra B:")
            for p in sq_b:
                marcatori_dict[p] = st.number_input(f"Gol di {p}", min_value=0, max_value=30, value=0, step=1, key=f"goals_b_{p}")

    st.markdown("---")
    submit_partita = st.button("💾 Salva Partita e Aggiorna Classifiche", use_container_width=True, type="primary")

    if submit_partita:
        errori = []
        
        if len(sq_a) != team_size:
            errori.append(f"La Squadra A deve contenere esattamente {team_size} giocatori (selezionati: {len(sq_a)}).")
            
        if len(sq_b) != team_size:
            errori.append(f"La Squadra B deve contenere esattamente {team_size} giocatori (selezionati: {len(sq_b)}).")
            
        duplicati = set(sq_a).intersection(set(sq_b))
        if duplicati:
            errori.append(f"I seguenti giocatori sono in entrambe le squadre: {', '.join(duplicati)}.")

        # Validazione quadratura gol individuali vs gol totali
        if registra_marcatori and len(sq_a) == team_size and len(sq_b) == team_size:
            sum_gol_a = sum(marcatori_dict.get(p, 0) for p in sq_a)
            sum_gol_b = sum(marcatori_dict.get(p, 0) for p in sq_b)

            if sum_gol_a != gol_a:
                errori.append(f"La somma dei gol individuali di Squadra A ({sum_gol_a}) non coincide con i Gol Totali inseriti ({gol_a}).")
            if sum_gol_b != gol_b:
                errori.append(f"La somma dei gol individuali di Squadra B ({sum_gol_b}) non coincide con i Gol Totali inseriti ({gol_b}).")

        if errori:
            for err in errori:
                st.error(f"❌ {err}")
        else:
            if gol_a > gol_b:
                esito = "Vittoria Squadra A"
            elif gol_b > gol_a:
                esito = "Vittoria Squadra B"
            else:
                esito = "Pareggio"

            try:
                nuovo_id = voting.next_identifier(df_partite, "id_partita", "match_id")
            except voting.VotingError as error:
                st.error(str(error))
                return

            marcatori_json = logic.serialize_marcatori(marcatori_dict)

            nuova_riga = {
                "id_partita": nuovo_id,
                "data": data_partita.strftime("%Y-%m-%d"),
                "squadra_a_giocatori": ", ".join(sq_a),
                "squadra_b_giocatori": ", ".join(sq_b),
                "gol_squadra_a": int(gol_a),
                "gol_squadra_b": int(gol_b),
                "esito": esito,
                "marcatori": marcatori_json
            }

            df_updated = pd.concat([df_partite, pd.DataFrame([nuova_riga])], ignore_index=True)
            storage.save_partite(df_updated)
            
            # Svuota prefill se era attivo
            st.session_state.pop("prefill_team_a", None)
            st.session_state.pop("prefill_team_b", None)
            st.session_state.pop("prefill_team_size", None)
            
            st.success("✅ Partita registrata con successo! Rating ELO e classifiche aggiornati.")
            st.balloons()
            st.rerun()


# ==============================================================================
# 7. VISTA E: ANAGRAFICA GIOCATORI (ADMIN ONLY MODIFICATIONS)
# ==============================================================================
def view_anagrafica(
    df_giocatori: pd.DataFrame, 
    df_partite: pd.DataFrame, 
    is_admin: bool
):
    st.markdown("<div class='main-title'>👤 Anagrafica Giocatori</div>", unsafe_allow_html=True)
    st.markdown("<div class='sub-title'>Gestione del gruppo, anagrafica e appartenenza alla Cerchia Ristretta</div>", unsafe_allow_html=True)

    if not is_admin:
        st.info("👁️ **Modalità Sola Lettura:** Puoi consultare l'elenco dei giocatori iscritti. L'aggiunta o modifica è riservata all'Amministratore.")
    else:
        # Inserimento nuovo giocatore
        with st.form("form_nuovo_giocatore", clear_on_submit=True):
            col_n1, col_n2 = st.columns([3, 2])
            with col_n1:
                nome_input = st.text_input("Nome e Cognome del Giocatore", placeholder="es. Mario Rossi")
            with col_n2:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                in_gruppo_check = st.checkbox("⭐ Includi nella Cerchia Ristretta", value=False)

            submit_giocatore = st.form_submit_button("➕ Aggiungi Giocatore", use_container_width=True)

            if submit_giocatore:
                nome_clean = nome_input.strip()
                if not nome_clean:
                    st.error("❌ Il nome del giocatore non può essere vuoto.")
                else:
                    nomi_esistenti = [str(n).strip().lower() for n in df_giocatori["nome_completo"].dropna().tolist()] if not df_giocatori.empty else []
                    if nome_clean.lower() in nomi_esistenti:
                        st.error(f"❌ Esiste già un giocatore registrato con il nome '{nome_clean}'.")
                    else:
                        try:
                            nuovo_id = voting.next_identifier(df_giocatori, "id_giocatore", "player_id")
                        except voting.VotingError as error:
                            st.error(str(error))
                            return

                        nuova_riga = {
                            "id_giocatore": nuovo_id,
                            "nome_completo": nome_clean,
                            "data_creazione": date.today().strftime("%Y-%m-%d"),
                            "in_gruppo_ristretto": bool(in_gruppo_check)
                        }

                        df_updated = pd.concat([df_giocatori, pd.DataFrame([nuova_riga])], ignore_index=True)
                        storage.save_giocatori(df_updated)
                        st.success(f"✅ Giocatore **{nome_clean}** aggiunto con successo (ID #{nuovo_id})!")
                        st.rerun()

        # Gestione Rapida Cerchia Ristretta
        with st.expander("⭐ Gestione Rapida Cerchia Ristretta", expanded=False):
            st.caption("Attiva o disattiva l'appartenenza alla cerchia ristretta con un clic:")
            if not df_giocatori.empty:
                for _, p_row in df_giocatori.sort_values(by="nome_completo").iterrows():
                    p_id = int(p_row["id_giocatore"])
                    p_name = str(p_row["nome_completo"])
                    p_status = bool(p_row.get("in_gruppo_ristretto", False))
                    
                    cg1, cg2 = st.columns([3, 1])
                    with cg1:
                        badge_icon = "⭐ **Cerchia Ristretta**" if p_status else "👤 *Esterno / Occasionale*"
                        st.write(f"**{p_name}** — {badge_icon}")
                    with cg2:
                        btn_label = "Rimuovi ❌" if p_status else "Aggiungi ⭐"
                        if st.button(btn_label, key=f"anag_toggle_{p_id}", use_container_width=True):
                            storage.toggle_giocatore_gruppo_ristretto(p_id, not p_status)
                            st.rerun()

        # Eliminazione Giocatore
        with st.expander("🗑️ Elimina un Giocatore", expanded=False):
            if df_giocatori.empty:
                st.info("Nessun giocatore registrato da eliminare.")
            else:
                lista_nomi_del = sorted(df_giocatori["nome_completo"].dropna().unique().tolist())
                del_player = st.selectbox("Seleziona il giocatore da eliminare:", options=lista_nomi_del, key="select_del_player")
                
                partite_con_giocatore = 0
                if not df_partite.empty:
                    for _, m in df_partite.iterrows():
                        raw = str(m.get("squadra_a_giocatori", "")) + ", " + str(m.get("squadra_b_giocatori", ""))
                        if del_player in [p.strip() for p in raw.split(",")]:
                            partite_con_giocatore += 1
                
                if partite_con_giocatore > 0:
                    st.warning(f"⚠️ **{del_player}** è presente in **{partite_con_giocatore}** partita/e registrata/e.")

                btn_del_gio = st.button(f"🗑️ Elimina '{del_player}'", type="primary", use_container_width=True, key="btn_del_single_player")
                if btn_del_gio:
                    df_updated = df_giocatori[df_giocatori["nome_completo"] != del_player].copy()
                    storage.save_giocatori(df_updated)
                    st.success(f"✅ Giocatore **{del_player}** eliminato!")
                    st.rerun()

    st.markdown("---")
    st.markdown(f"### 📋 Elenco Giocatori Iscritti ({len(df_giocatori)})")
    
    if df_giocatori.empty:
        st.info("Nessun giocatore registrato.")
    else:
        df_view = df_giocatori.sort_values(by="id_giocatore", ascending=True).copy()
        if "in_gruppo_ristretto" in df_view.columns:
            df_view["Cerchia Ristretta"] = df_view["in_gruppo_ristretto"].apply(lambda x: "⭐ Membro Fisso" if bool(x) else "👤 Occasionale")
        else:
            df_view["Cerchia Ristretta"] = "👤 Occasionale"

        st.dataframe(
            df_view[["id_giocatore", "nome_completo", "Cerchia Ristretta", "data_creazione"]],
            use_container_width=True,
            hide_index=True,
            column_config={
                "id_giocatore": st.column_config.NumberColumn("ID", width="small"),
                "nome_completo": st.column_config.TextColumn("Nome Completo", width="medium"),
                "Cerchia Ristretta": st.column_config.TextColumn("Status Gruppo", width="medium", help="Appartenenza al Gruppo Ristretto"),
                "data_creazione": st.column_config.TextColumn("Data Iscrizione", width="small"),
            }
        )


# ==============================================================================
# 8. VISTA F: STORICO PARTITE (VIEW + ADMIN EDIT & DELETE)
# ==============================================================================
def view_match_history(
    df_giocatori: pd.DataFrame,
    df_partite: pd.DataFrame, 
    is_admin: bool,
    df_voti: Optional[pd.DataFrame] = None
):
    st.markdown("<div class='main-title'>📜 Storico Partite</div>", unsafe_allow_html=True)
    st.markdown("<div class='sub-title'>Archivio in stile Champions League di tutte le sfide disputate con risultato, formato, formazioni e marcatori</div>", unsafe_allow_html=True)

    if df_partite.empty:
        st.info("Nessuna partita presente nello storico.")
        return

    lista_tutti_giocatori = sorted(df_giocatori["nome_completo"].dropna().unique().tolist()) if not df_giocatori.empty else []

    # Sezione Funzionalità Amministratore (Modifica & Cancellazione)
    if is_admin:
        tab_admin_edit, tab_admin_del = st.tabs(["✏️ Modifica Partita Pregressa", "🗑️ Elimina Partita"])

        # TAB MODIFICA PARTITA
        with tab_admin_edit:
            st.caption("Modifica data, formato, formazioni, risultato e **assegna retroattivamente i marcatori individuali** per qualsiasi partita passata.")
            
            opzioni_edit_partite = {}
            for _, m in df_partite.sort_values(by=["data", "id_partita"], ascending=[False, False]).iterrows():
                id_p = m.get("id_partita", "")
                d = m.get("data", "")
                g_a = m.get("gol_squadra_a", 0)
                g_b = m.get("gol_squadra_b", 0)
                esito = m.get("esito", "")
                label = f"Partita #{id_p} del {d} — A ({g_a}) vs B ({g_b}) [{esito}]"
                opzioni_edit_partite[label] = id_p

            match_scelto_str = st.selectbox("Seleziona la partita da modificare:", options=list(opzioni_edit_partite.keys()), key="select_edit_match_admin")
            id_partita_da_modificare = opzioni_edit_partite[match_scelto_str]

            # Carica dati attuali partita
            match_curr = df_partite[df_partite["id_partita"] == id_partita_da_modificare].iloc[0]
            
            # Data di default
            try:
                data_curr = datetime.strptime(str(match_curr.get("data", "")), "%Y-%m-%d").date()
            except Exception:
                data_curr = date.today()

            sq_a_curr = [p.strip() for p in str(match_curr.get("squadra_a_giocatori", "")).split(",") if p.strip()]
            sq_b_curr = [p.strip() for p in str(match_curr.get("squadra_b_giocatori", "")).split(",") if p.strip()]
            gol_a_curr = int(match_curr.get("gol_squadra_a", 0))
            gol_b_curr = int(match_curr.get("gol_squadra_b", 0))
            marcatori_curr = logic.parse_marcatori(match_curr.get("marcatori", ""))

            inferred_size = max(len(sq_a_curr), len(sq_b_curr)) or logic.DEFAULT_TEAM_SIZE
            edit_size_options = sorted(set(logic.SUPPORTED_TEAM_SIZES + [inferred_size]))

            col_opt_size, col_opt_scorers = st.columns(2)
            with col_opt_size:
                edit_team_size = st.selectbox(
                    "📐 Formato Partita",
                    options=edit_size_options,
                    index=edit_size_options.index(inferred_size),
                    format_func=lambda n: f"{n} vs {n} ({2 * n} giocatori)",
                    key=f"edit_team_size_{id_partita_da_modificare}",
                )
            with col_opt_scorers:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                registra_marcatori_mod = st.toggle(
                    "Registra i marcatori",
                    value=logic.has_scorer_detail(gol_a_curr, gol_b_curr, match_curr.get("marcatori", "")),
                    key=f"edit_registra_marcatori_{id_partita_da_modificare}",
                    help="Disattiva per tenere la gara con il solo risultato, senza i gol dei singoli giocatori.",
                )

            edit_key_a = f"edit_sq_a_{id_partita_da_modificare}"
            edit_key_b = f"edit_sq_b_{id_partita_da_modificare}"
            _clamp_multiselect_state(edit_key_a, lista_tutti_giocatori, edit_team_size)
            _clamp_multiselect_state(edit_key_b, lista_tutti_giocatori, edit_team_size)

            # Form di modifica
            with st.form(f"form_edit_match_{id_partita_da_modificare}", clear_on_submit=False):
                data_mod = st.date_input("📅 Data Partita", value=data_curr, key=f"edit_data_{id_partita_da_modificare}")

                col_ed_a, col_ed_b = st.columns(2)
                with col_ed_a:
                    st.markdown("##### 🟨 Squadra A")
                    # Assicurati che i default siano nella lista opzioni
                    valid_sq_a_defs = [p for p in sq_a_curr if p in lista_tutti_giocatori][:edit_team_size]
                    sq_a_mod = st.multiselect(
                        f"{edit_team_size} Giocatori Squadra A:",
                        options=lista_tutti_giocatori,
                        default=valid_sq_a_defs,
                        max_selections=edit_team_size,
                        key=edit_key_a
                    )
                    st.caption(f"Selezionati: {len(sq_a_mod)}/{edit_team_size}")
                    gol_a_mod = st.number_input("Gol Totali Squadra A 🟨", min_value=0, max_value=50, value=gol_a_curr, step=1, key=f"edit_gol_a_{id_partita_da_modificare}")

                with col_ed_b:
                    st.markdown("##### 🟦 Squadra B")
                    valid_sq_b_defs = [p for p in sq_b_curr if p in lista_tutti_giocatori][:edit_team_size]
                    sq_b_mod = st.multiselect(
                        f"{edit_team_size} Giocatori Squadra B:",
                        options=lista_tutti_giocatori,
                        default=valid_sq_b_defs,
                        max_selections=edit_team_size,
                        key=edit_key_b
                    )
                    st.caption(f"Selezionati: {len(sq_b_mod)}/{edit_team_size}")
                    gol_b_mod = st.number_input("Gol Totali Squadra B 🟦", min_value=0, max_value=50, value=gol_b_curr, step=1, key=f"edit_gol_b_{id_partita_da_modificare}")

                st.markdown("##### 🎯 Assegnazione Gol Individuali Marcatori")
                marcatori_mod_dict = {}
                if not registra_marcatori_mod:
                    st.caption("Solo risultato: i gol individuali non verranno salvati.")

                col_gm_a, col_gm_b = st.columns(2)
                with col_gm_a:
                    st.markdown("###### Gol Giocatori Squadra A:")
                    for p in (sq_a_mod if registra_marcatori_mod else []):
                        val_prev = int(marcatori_curr.get(p, 0))
                        marcatori_mod_dict[p] = st.number_input(f"Gol di {p}", min_value=0, max_value=30, value=val_prev, step=1, key=f"edit_goals_a_{id_partita_da_modificare}_{p}")

                with col_gm_b:
                    st.markdown("###### Gol Giocatori Squadra B:")
                    for p in (sq_b_mod if registra_marcatori_mod else []):
                        val_prev = int(marcatori_curr.get(p, 0))
                        marcatori_mod_dict[p] = st.number_input(f"Gol di {p}", min_value=0, max_value=30, value=val_prev, step=1, key=f"edit_goals_b_{id_partita_da_modificare}_{p}")

                salva_modifiche_btn = st.form_submit_button("💾 Salva Modifiche Partita", type="primary", use_container_width=True)

                if salva_modifiche_btn:
                    errs = []
                    if len(sq_a_mod) != edit_team_size:
                        errs.append(f"La Squadra A deve contenere esattamente {edit_team_size} giocatori (selezionati: {len(sq_a_mod)}).")
                    if len(sq_b_mod) != edit_team_size:
                        errs.append(f"La Squadra B deve contenere esattamente {edit_team_size} giocatori (selezionati: {len(sq_b_mod)}).")
                    
                    dupls = set(sq_a_mod).intersection(set(sq_b_mod))
                    if dupls:
                        errs.append(f"Giocatori assegnati a entrambe le squadre: {', '.join(dupls)}")

                    sum_gol_indiv = sum(marcatori_mod_dict.values())
                    tot_gol_dichiarati = gol_a_mod + gol_b_mod
                    if sum_gol_indiv > tot_gol_dichiarati:
                        errs.append(f"La somma dei gol individuali ({sum_gol_indiv}) supera il totale gol del match ({tot_gol_dichiarati}).")

                    if errs:
                        for e in errs:
                            st.error(f"❌ {e}")
                    else:
                        if gol_a_mod > gol_b_mod:
                            esito_mod = "Vittoria Squadra A"
                        elif gol_b_mod > gol_a_mod:
                            esito_mod = "Vittoria Squadra B"
                        else:
                            esito_mod = "Pareggio"

                        marcatori_clean = {k: int(v) for k, v in marcatori_mod_dict.items() if int(v) > 0}
                        marcatori_json_mod = logic.serialize_marcatori(marcatori_clean)

                        update_payload = {
                            "data": data_mod.strftime("%Y-%m-%d"),
                            "squadra_a_giocatori": ", ".join(sq_a_mod),
                            "squadra_b_giocatori": ", ".join(sq_b_mod),
                            "gol_squadra_a": int(gol_a_mod),
                            "gol_squadra_b": int(gol_b_mod),
                            "esito": esito_mod,
                            "marcatori": marcatori_json_mod
                        }

                        storage.update_partita(id_partita_da_modificare, update_payload)
                        st.success(f"✅ Partita #{id_partita_da_modificare} aggiornata con successo! Tutte le classifiche ed ELO sono stati ricalcolati.")
                        st.rerun()

        # TAB CANCELLAZIONE PARTITA
        with tab_admin_del:
            opzioni_del_partite = {}
            for _, m in df_partite.sort_values(by=["data", "id_partita"], ascending=[False, False]).iterrows():
                id_p = m.get("id_partita", "")
                d = m.get("data", "")
                g_a = m.get("gol_squadra_a", 0)
                g_b = m.get("gol_squadra_b", 0)
                esito = m.get("esito", "")
                label = f"Partita #{id_p} del {d} — A ({g_a}) vs B ({g_b}) [{esito}]"
                opzioni_del_partite[label] = id_p

            scelta_del_str = st.selectbox("Seleziona la partita da eliminare:", options=list(opzioni_del_partite.keys()), key="select_del_match_tab")
            id_da_eliminare = opzioni_del_partite[scelta_del_str]

            if st.button("🗑️ Elimina Partita Selezionata", type="primary", use_container_width=True, key="btn_del_match_tab"):
                df_updated = df_partite[df_partite["id_partita"] != id_da_eliminare].copy()
                storage.save_partite(df_updated)
                st.success("✅ Partita eliminata con successo!")
                st.rerun()

        st.markdown("---")

    # Ordinamento cronologico inverso e rendering Champions League Match Cards
    df_sorted = df_partite.sort_values(by=["data", "id_partita"], ascending=[False, False]).reset_index(drop=True)

    for _, match in df_sorted.iterrows():
        ui_components.render_champions_scoreboard(match)


# ==============================================================================
# 9. MAIN ROUTER & APP
# ==============================================================================
def main():
    # Inizializzazione Session State
    if "authenticated" not in st.session_state:
        st.session_state["authenticated"] = False
    if "user_role" not in st.session_state:
        st.session_state["user_role"] = "viewer"

    # Controllo Autenticazione PIN Gate
    if not st.session_state["authenticated"]:
        render_pin_gate()
        return

    if st.session_state.get("user_role") == "admin" and not voting.is_private_admin():
        st.session_state["authenticated"] = False
        st.session_state["user_role"] = "viewer"
        st.session_state.pop("admin_signature", None)
        st.session_state.pop("voting_identity", None)
        st.rerun()
    is_admin = voting.is_private_admin()

    # Caricamento Dati
    df_giocatori, df_partite, df_convocazioni, df_voti, storage_source, storage_error = storage.load_data()

    # Sidebar
    with st.sidebar:
        st.markdown("### ⚽ Calcetto Manager")
        
        # Badge Ruolo
        if is_admin:
            st.markdown("<span class='role-badge-admin'>🛡️ AMMINISTRATORE</span>", unsafe_allow_html=True)
        else:
            st.markdown("<span class='role-badge-viewer'>👁️ SOLA LETTURA (VIEWER)</span>", unsafe_allow_html=True)

        st.caption(f"Persistenza: **{storage_source}**")

        # Diagnostica Fallback Google Sheets
        if storage_error and storage_source != "Google Sheets (Cloud)":
            with st.expander("⚠️ Diagnostica Fallback GSheets", expanded=True):
                st.warning(f"**Dettaglio Errore:**\n\n{storage_error}")
                if st.button("🔄 Riprova Connessione GSheets", key="btn_retry_gsheets_sidebar", use_container_width=True):
                    st.cache_data.clear()
                    st.rerun()

        st.markdown("---")

        opzioni_menu = [
            "🏆 Tabellone & Classifiche",
            "🏆 Classifica Amici (Gruppo Ristretto)",
            "🔥 Stati di Forma",
            "⚖️ Generatore Automatico Squadre Equilibrate",
            "➕ Aggiungi Nuova Partita",
            "👤 Anagrafica Giocatori",
            "📜 Storico Partite"
        ]

        target_nav = st.session_state.pop("nav_target", None)
        default_index = opzioni_menu.index(target_nav) if target_nav in opzioni_menu else 0

        scelta_menu = st.radio(
            "Navigazione Sezioni:",
            options=opzioni_menu,
            index=default_index
        )

        st.markdown("---")

        # Gestione Admin / Reset (Solo Admin)
        if is_admin:
            with st.expander("⚙️ Gestione & Reset Dati", expanded=False):
                st.caption("Strumenti amministrativi per la gestione rapida dell'archivio.")
                
                # Reset Dati Demo
                if st.button("🔄 Ripristina Dati Esempio", use_container_width=True):
                    storage.reset_all_to_demo()
                    st.success("Dati demo ripristinati!")
                    st.rerun()

                # Svuota Partite
                if st.button("🧹 Svuota Tutte le Partite", use_container_width=True):
                    storage.save_partite(pd.DataFrame(columns=["id_partita", "data", "squadra_a_giocatori", "squadra_b_giocatori", "gol_squadra_a", "gol_squadra_b", "esito", "marcatori"]))
                    st.success("Tutte le partite sono state rimosse.")
                    st.rerun()

                # Svuota Giocatori
                if st.button("👥 Svuota Tutti i Giocatori", use_container_width=True):
                    storage.save_giocatori(pd.DataFrame(columns=["id_giocatore", "nome_completo", "data_creazione", "in_gruppo_ristretto"]))
                    st.success("Tutti i giocatori sono stati rimossi.")
                    st.rerun()

        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🚪 Logout", use_container_width=True):
            st.session_state["authenticated"] = False
            st.session_state["user_role"] = "viewer"
            st.session_state.pop("admin_signature", None)
            st.session_state.pop("voting_identity", None)
            st.rerun()

    # Router Viste
    if scelta_menu == "🏆 Tabellone & Classifiche":
        view_dashboard(df_giocatori, df_partite, df_voti, storage_source)
    elif scelta_menu == "🏆 Classifica Amici (Gruppo Ristretto)":
        view_gruppo_ristretto(df_giocatori, df_partite, df_voti, storage_source, is_admin)
    elif scelta_menu == "🔥 Stati di Forma":
        view_stati_di_forma(df_giocatori, df_partite, storage_source)
    elif scelta_menu == "⚖️ Generatore Automatico Squadre Equilibrate":
        view_generatore_squadre(df_giocatori, df_partite, is_admin, df_voti=df_voti)
    elif scelta_menu == "➕ Aggiungi Nuova Partita":
        view_add_match(df_giocatori, df_partite, is_admin)
    elif scelta_menu == "👤 Anagrafica Giocatori":
        view_anagrafica(df_giocatori, df_partite, is_admin)
    elif scelta_menu == "📜 Storico Partite":
        view_match_history(df_giocatori, df_partite, is_admin, df_voti=df_voti)


if __name__ == "__main__":
    main()

