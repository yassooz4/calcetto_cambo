import base64
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.oauth2.service_account import Credentials

import storage
import voting


def _generate_rsa_pems():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pkcs8 = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    pkcs1 = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    return pkcs8, pkcs1


class AdminPinAndRateLimitTests(unittest.TestCase):
    def test_admin_pin_found_across_toml_layouts_and_types(self):
        fkey = Fernet.generate_key().decode("ascii")
        layouts = [
            {"auth": {"admin_pin": "5597", "voting_key": fkey}},
            {"auth": {"admin_pin": 5597, "voting_key": fkey}},
            {"auth": {"admin_pin": "  5597  ", "voting_key": f" '{fkey}' "}},
            {"admin_pin": "5597", "voting_key": fkey},
            {"admin_pin": 5597, "voting_key": fkey},
            {"connections": {"gsheets": {"spreadsheet": "abc", "admin_pin": "5597", "voting_key": fkey}}},
        ]
        for secrets_dict in layouts:
            with self.subTest(secrets_dict=list(secrets_dict.keys())):
                stub = SimpleNamespace(secrets=secrets_dict, session_state={}, context=SimpleNamespace(ip_address=None))
                with patch.object(voting, "st", stub):
                    self.assertEqual(voting.admin_pin(), "5597")
                    self.assertIsNotNone(voting.cipher())

    def test_shared_proxy_ip_isolates_sessions_and_clear_attempts_resets(self):
        runtime = (threading.RLock(), {})
        s1 = SimpleNamespace(secrets={}, session_state={}, context=SimpleNamespace(ip_address="10.0.1.25"))
        s2 = SimpleNamespace(secrets={}, session_state={}, context=SimpleNamespace(ip_address="10.0.1.25"))

        with patch.object(voting, "_runtime", lambda: runtime):
            with patch.object(voting, "st", s1):
                for _ in range(5):
                    voting.failed_attempt("app")
                with self.assertRaises(voting.VotingError):
                    voting.check_attempts("app")

            # Un'altra sessione dietro lo stesso IP proxy interno NON è bloccata
            with patch.object(voting, "st", s2):
                voting.check_attempts("app")

            # clear_attempts sblocca immediatamente la sessione 1
            with patch.object(voting, "st", s1):
                voting.clear_attempts("app")
                voting.check_attempts("app")


class PinGateFlowTests(unittest.TestCase):
    def test_viewer_5678_works_even_during_admin_lockout_and_error_is_consumed_once(self):
        import app as calcetto_app

        runtime = (threading.RLock(), {})
        state = {}
        captured_keypad_calls = []
        next_event = [None]

        def fake_keypad(**kwargs):
            captured_keypad_calls.append(kwargs)
            return next_event[0]

        class RerunTriggered(Exception):
            pass

        def fake_rerun():
            raise RerunTriggered()

        fake_data = (pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), "Google Sheets (Cloud)", None)
        stub_voting_st = SimpleNamespace(
            secrets={"auth": {"admin_pin": "5597"}},
            session_state=state,
            context=SimpleNamespace(ip_address=None),
        )

        with patch.object(voting, "_runtime", lambda: runtime), \
             patch.object(voting, "st", stub_voting_st), \
             patch.object(calcetto_app.st, "session_state", state), \
             patch.object(calcetto_app.st, "rerun", fake_rerun), \
             patch.object(calcetto_app.storage, "load_data", lambda: fake_data), \
             patch.object(calcetto_app.ui_components, "render_ios_pin_keypad", fake_keypad):

            # 1. Cinque tentativi errati mandano in lockout i tentativi admin
            for idx in range(1, 6):
                next_event[0] = {"pin": "1111", "nonce": idx}
                with self.assertRaises(RerunTriggered):
                    calcetto_app.render_pin_gate()

            # Al render successivo l'errore viene passato UNA volta con error_nonce=5 e rimosso da session_state
            calcetto_app.render_pin_gate()
            self.assertEqual(captured_keypad_calls[-1]["error_nonce"], 5)
            self.assertIn("Passcode non valido", captured_keypad_calls[-1]["error_msg"])
            self.assertNotIn("pin_error", state)

            # Un ulteriore render (es. resize) riceve error_msg vuoto, senza mai resettare il tastierino
            calcetto_app.render_pin_gate()
            self.assertEqual(captured_keypad_calls[-1]["error_msg"], "")
            self.assertIsNone(captured_keypad_calls[-1]["error_nonce"])

            # 2. Durante il lockout admin, un 6° tentativo errato mostra "Troppi tentativi"
            next_event[0] = {"pin": "5597", "nonce": 6}
            with self.assertRaises(RerunTriggered):
                calcetto_app.render_pin_gate()
            self.assertIn("Troppi tentativi", state["pin_error"]["msg"])

            # 3. Ma il PIN pubblico Viewer 5678 ENTRA SUBITO senza alcun blocco!
            next_event[0] = {"pin": "5678", "nonce": 7}
            with self.assertRaises(RerunTriggered):
                calcetto_app.render_pin_gate()
            self.assertTrue(state["authenticated"])
            self.assertEqual(state["user_role"], "viewer")

    def test_admin_pin_5597_authenticates_and_missing_pin_shows_clear_diagnostic(self):
        import app as calcetto_app

        runtime = (threading.RLock(), {})
        state = {}

        class RerunTriggered(Exception):
            pass

        fake_data = (pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), "Locale (CSV)", None)

        # Caso A: admin_pin mancante nei Secrets -> messaggio diagnostico esplicito
        stub_empty = SimpleNamespace(secrets={}, session_state=state, context=SimpleNamespace(ip_address=None))
        with patch.object(voting, "_runtime", lambda: runtime), \
             patch.object(voting, "st", stub_empty), \
             patch.object(calcetto_app.st, "session_state", state), \
             patch.object(calcetto_app.st, "rerun", lambda: (_ for _ in ()).throw(RerunTriggered())), \
             patch.object(calcetto_app.storage, "load_data", lambda: fake_data), \
             patch.object(calcetto_app.ui_components, "render_ios_pin_keypad", lambda **kw: {"pin": "5597", "nonce": 10}):
            with self.assertRaises(RerunTriggered):
                calcetto_app.render_pin_gate()
            self.assertIn("PIN Admin non configurato", state["pin_error"]["msg"])

        # Caso B: admin_pin = 5597 configurato -> accesso amministratore immediato
        state.clear()
        stub_ok = SimpleNamespace(secrets={"auth": {"admin_pin": 5597}}, session_state=state, context=SimpleNamespace(ip_address=None))
        with patch.object(voting, "_runtime", lambda: runtime), \
             patch.object(voting, "st", stub_ok), \
             patch.object(calcetto_app.st, "session_state", state), \
             patch.object(calcetto_app.st, "rerun", lambda: (_ for _ in ()).throw(RerunTriggered())), \
             patch.object(calcetto_app.storage, "load_data", lambda: fake_data), \
             patch.object(calcetto_app.ui_components, "render_ios_pin_keypad", lambda **kw: {"pin": "5597", "nonce": 11}):
            with self.assertRaises(RerunTriggered):
                calcetto_app.render_pin_gate()
            self.assertTrue(state["authenticated"])
            self.assertEqual(state["user_role"], "admin")
            self.assertTrue(voting.is_private_admin())


class GoogleSheetsStorageResilienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pkcs8_pem, cls.pkcs1_pem = _generate_rsa_pems()

    def _base_sa(self, private_key: str) -> dict:
        return {
            "type": "service_account",
            "project_id": "calcetto-test",
            "private_key_id": "key123",
            "private_key": private_key,
            "client_email": "bot@calcetto-test.iam.gserviceaccount.com",
            "client_id": "123456789",
            "token_uri": "https://oauth2.googleapis.com/token",
        }

    def test_pkcs8_and_pkcs1_keys_deserialize_with_cryptography(self):
        # 1. PKCS#8 con escape \n su singola riga e padding '=' rimosso
        escaped_no_pad = self.pkcs8_pem.replace("\n", "\\n").replace("=", "")
        san_pkcs8 = storage.sanitize_private_key(escaped_no_pad)
        creds8 = Credentials.from_service_account_info(self._base_sa(san_pkcs8))
        self.assertEqual(creds8.service_account_email, "bot@calcetto-test.iam.gserviceaccount.com")

        # 2. PKCS#1 (BEGIN RSA PRIVATE KEY) mantiene il proprio header e viene deserializzato da cryptography>=42
        san_pkcs1 = storage.sanitize_private_key(self.pkcs1_pem)
        self.assertIn("-----BEGIN RSA PRIVATE KEY-----", san_pkcs1)
        creds1 = Credentials.from_service_account_info(self._base_sa(san_pkcs1))
        self.assertEqual(creds1.service_account_email, "bot@calcetto-test.iam.gserviceaccount.com")

    def test_gsheets_config_recovers_from_auth_section_collision_and_base64_json(self):
        # Caso 1: [auth] aggiunto in cima a secrets.toml senza header [connections.gsheets]
        collided_secrets = {
            "auth": {
                "admin_pin": "5597",
                "spreadsheet": "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/edit",
                **self._base_sa(self.pkcs8_pem),
            }
        }
        with patch.object(storage, "st", SimpleNamespace(secrets=collided_secrets)):
            sa_info, target, err = storage.get_gsheets_config()
            self.assertIsNone(err)
            self.assertIn("1AbCdEfGhIjKlMnOpQrStUvWxYz123456", target)
            self.assertEqual(sa_info["client_email"], "bot@calcetto-test.iam.gserviceaccount.com")

        # Caso 2: Credenziali codificate in Base64 JSON
        blob = dict(self._base_sa(self.pkcs8_pem), spreadsheet="sheet_id_12345678901234567890123456")
        b64_str = base64.b64encode(json.dumps(blob).encode("utf-8")).decode("ascii")
        with patch.object(storage, "st", SimpleNamespace(secrets={"gcp_base64": b64_str})):
            sa_info, target, err = storage.get_gsheets_config()
            self.assertIsNone(err)
            self.assertEqual(target, "sheet_id_12345678901234567890123456")
            self.assertEqual(sa_info["client_email"], "bot@calcetto-test.iam.gserviceaccount.com")

    def test_failed_gsheets_load_is_not_cached_for_5_minutes(self):
        storage._load_gsheets_data_cached.clear()
        calls = [0]

        class FakeSheet:
            def worksheet(self, name):
                return SimpleNamespace(get_all_values=lambda: [])

        def flaky_spreadsheet():
            calls[0] += 1
            if calls[0] == 1:
                return None, "Errore di rete temporaneo"
            return FakeSheet(), None

        with patch.object(storage, "get_gsheets_spreadsheet", flaky_spreadsheet):
            # Primo tentativo: fallisce e cade su Locale (CSV)
            *_, src1, err1 = storage.load_data()
            self.assertEqual(src1, "Locale (CSV)")
            self.assertIn("Errore di rete temporaneo", err1)

            # Secondo tentativo immediato (senza clear manuale): riprova Google Sheets e si collega!
            *_, src2, err2 = storage.load_data()
            self.assertEqual(src2, "Google Sheets (Cloud)")
            self.assertIsNone(err2)
            self.assertEqual(calls[0], 2)

        storage._load_gsheets_data_cached.clear()


if __name__ == "__main__":
    unittest.main()
