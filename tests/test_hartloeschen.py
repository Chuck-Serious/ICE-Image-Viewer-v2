"""Panel-Hartlöschen eines Benutzers als geschützter Sonderpfad
(TB-19d, Issue #22).

Abgedeckte Nahtstellen (Seams) des Tickets:

(1) GET /admin/users/{id}/marker: ZÄHLER der Bildmarker (image_views,
    favorites, private_marks) — Grundlage der Panel-Warnung; keine
    Pfade/Ids, nur Zahlen (ADR-0006-Ratbarkeit: Endpunkte hinter
    erfordere_panel_admin, private_marks-Existenz admin-visuell ok).
(2) DELETE /admin/users/{id}?marker_mit=0|1: zwei Varianten, NIE
    stillschweigend — (a) nur Nutzer, Marker bleiben bewusst als
    Waisen zurück (Entscheid dokumentiert, docs/adr/0013); (b) Nutzer
    + alle zugehörigen Marker (explizit gewählt). Kontoinfrastruktur
    (devices, invite_codes) wird in BEIDEN Varianten mitgeführt;
    pending_requests bleibt (E-Mail-Ebene, Wiederanlauf).
(3) Letzter-Admin-Schutz wie TB-19c (409, Key + Platzhalter,
    admin.users.letzter_admin); gesperrte/pending Nutzer löschbar.
(4) FK-Integrität: PRAGMA foreign_keys ist in app/db.py NICHT aktiv
    (nur WAL) — SQLite erzwingt nirgends Constraints; der Entscheid
    „Waisen zulassen / explizit löschen“ wird testseitig abgesichert
    statt auf die Datenbank geschoben.
(5) i18n: neue FE-Texte (Namespace admin.users.loeschen.*) in allen
    VIER Sprachdateien synchron (Keymengen-Identität; Resolver
    app/i18n.py: Backend schickt nur Key + Platzhalter).
(6) Panel-Oberfläche: Lösch-Ablauf im BESTEHENDEN TB-19b-IIFE (kein
    zweites Script), Warnung mit Zähler, Checkbox 'Marker mitlöschen'.

Strategie wie test_flag_editor.py: echter FastAPI-Server via
TestClient, echte Temp-SQLite, per Cookie gesetzte echte Gerätetokens;
kein Mocking.
"""

import sqlite3

import pytest

from app.security import COOKIE_NAME, hash_token


#: Key des Letzter-Admin-Schutzes (geteilt mit TB-19c, TB-23-Policy).
KEY_LETZTER_ADMIN = "admin.users.letzter_admin"

#: Keyspace des Löschdialogs (muss in ALLEN VIER Sprachdateien leben).
LOESCH_KEYS = frozenset({
    "admin.users.loeschen.knopf",
    "admin.users.loeschen.frage",
    "admin.users.loeschen.warnung",
    "admin.users.loeschen.keine_marker",
    "admin.users.loeschen.marker_mit",
    "admin.users.loeschen.bestaetigen",
    "admin.users.loeschen.abbrechen",
    "admin.users.loeschen.erfolg",
    "admin.users.loeschen.fehler",
})

EMAIL_ADMIN = "chefin@example.org"


# ──────────────── gemeinsamer Testaufbau (Echt-Server, echte DB) ───────────


def verbinde(db_pfad: str) -> sqlite3.Connection:
    """Testverbindung mit Row-Zugriff nach Spaltenname."""
    conn = sqlite3.connect(db_pfad)
    conn.row_factory = sqlite3.Row
    return conn


def baue_app(tmp_path, **settings_extra):
    """App mit injizierten Test-Settings: isolierte DB, Cookie unsicher."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        media_path=str(tmp_path / "images"),
        db_path=str(tmp_path / "viewer.sqlite3"),
        admin_token="test-admin-token",
        cookie_secure=False,
        **settings_extra,
    )
    return TestClient(create_app(settings=settings))


@pytest.fixture()
def client(tmp_path):
    """Standard-Client mit isolierter DB."""
    with baue_app(tmp_path) as aktiver_client:
        yield aktiver_client


def seed_nutzer(db_pfad: str, email: str, *, is_admin: bool = False,
                gesperrt: bool = False) -> int:
    """Legt einen Benutzer direkt in der DB an; gibt die user_id zurück."""
    conn = verbinde(db_pfad)
    try:
        flags = {"download": 0, "upload": 0, "rotate": 0, "mark_private": 0,
                 "edit_description": 0, "edit_capture_date": 0}
        namen = ", ".join(["email", *flags.keys(), "is_admin", "gesperrt",
                           "created_at"])
        platzhalter = ", ".join(["?"] * (len(flags) + 4))
        cur = conn.execute(
            f"INSERT INTO users ({namen}) VALUES ({platzhalter})",
            [email, *flags.values(), int(is_admin), int(gesperrt),
             "2026-12-07T10:00:00+00:00"],
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def gerät_anlegen(db_pfad: str, user_id: int, token: str) -> None:
    """Device-Zeile mit Klartext-Token (Cookie = Klartext, DB = Hash)."""
    conn = verbinde(db_pfad)
    try:
        moment = "2026-12-07T10:00:00+00:00"
        conn.execute(
            "INSERT INTO devices (user_id, token_hash, label, created_at,"
            " last_seen_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, hash_token(token), "Testgerät", moment, moment),
        )
        conn.commit()
    finally:
        conn.close()


def als_angemeldet(client, db_pfad: str, email: str, *,
                   is_admin: bool, token: str) -> int:
    """Seedet Benutzer + Gerät und legt den Session-Cookie auf den Client."""
    uid = seed_nutzer(db_pfad, email, is_admin=is_admin)
    gerät_anlegen(db_pfad, uid, token)
    client.cookies.set(COOKIE_NAME, token)
    return uid


def seed_marker_basis(db_pfad: str) -> list[int]:
    """Legt Katalogtabellen + Bild-Pool (3 Bilder) an; Rückgabe: Bild-Ids.
    Idempotent: Bestehende Bilder werden wiederverwendet (Mehrfachaufruf
    je Test ist erlaubt)."""
    from app.catalog import ensure_schema as ensure_katalog
    from app.views_state import ensure_views_schema

    conn = verbinde(db_pfad)
    try:
        ensure_katalog(conn)
        ensure_views_schema(conn)
        vorhandene = [int(zeile[0]) for zeile in
                      conn.execute("SELECT id FROM images"
                                   " ORDER BY id LIMIT 3")]
        if len(vorhandene) >= 3:
            return vorhandene
        bild_ids = list(vorhandene)
        for nr in range(3):
            cur = conn.execute(
                "INSERT INTO images (path_rel, album) VALUES (?, ?)",
                (f"Urlaub/bild{nr}.png", "Urlaub"),
            )
            bild_ids.append(int(cur.lastrowid))
        conn.commit()
    finally:
        conn.close()
    return bild_ids


def seed_marker(db_pfad: str, user_id: int, bilder: list[int],
                *, views: int, favoriten: int, private: int) -> None:
    """Beimpft genau views/favoriten/private Marker-Zeilen des Nutzers."""
    from app.views_state import ensure_views_schema

    conn = verbinde(db_pfad)
    try:
        ensure_views_schema(conn)
        moment = "2026-12-07T10:00:00+00:00"
        for image_id in bilder[:views]:
            conn.execute(
                "INSERT INTO image_views (user_id, image_id, viewed_at)"
                " VALUES (?, ?, ?)", (user_id, image_id, moment))
        for image_id in bilder[:favoriten]:
            conn.execute(
                "INSERT INTO favorites (user_id, image_id, created_at)"
                " VALUES (?, ?, ?)", (user_id, image_id, moment))
        for image_id in bilder[:private]:
            # private_marks ist GLOBAL pro Bild (PK image_id) — der Helper
            # beansprucht die Markierung für den Seed-Nutzer:
            conn.execute("DELETE FROM private_marks WHERE image_id = ?",
                         (image_id,))
            conn.execute(
                "INSERT INTO private_marks (image_id, marked_by, marked_at)"
                " VALUES (?, ?, ?)", (image_id, user_id, moment))
        conn.commit()
    finally:
        conn.close()


def zaehle(db_pfad: str, sql: str, parameter=()) -> int:
    conn = verbinde(db_pfad)
    try:
        return int(conn.execute(sql, parameter).fetchone()[0])
    finally:
        conn.close()


def id_von(db_pfad: str, email: str) -> int:
    return zaehle(db_pfad, "SELECT id FROM users WHERE email = ?",
                  (email,)) or seed_nutzer(db_pfad, email)


# ══════════ Seam (1): Marker-Zähler (GET /admin/users/{id}/marker) ══════════


def test_marker_zaehler_zaehlt_drei_tabellen_korrekt_und_isoliert(client):
    """Der Zähler meldet die WAHREN Zeilenzahlen je Markertabelle plus
    Gesamtsumme — ausschließlich des abgefragten Nutzers (Bertilons
    Zeilen fließen NICHT in Annas Zähler ein)."""
    db_pfad = client.app.state.settings.db_path
    uid_a = als_angemeldet(client, db_pfad, "anna@example.org",
                           is_admin=True, token="tok-a")
    bert_id = seed_nutzer(db_pfad, "bert@example.org")
    bilder = seed_marker_basis(db_pfad)
    seed_marker(db_pfad, uid_a, bilder, views=2, favoriten=1, private=1)
    seed_marker(db_pfad, bert_id, bilder, views=1, favoriten=0, private=0)

    resp = client.get(f"/admin/users/{uid_a}/marker")
    assert resp.status_code == 200
    stand = resp.json()

    assert stand["image_views"] == 2
    assert stand["favorites"] == 1
    assert stand["private_marks"] == 1
    assert stand["gesamt"] == 4
    assert stand["id"] == uid_a
    assert stand["email"] == "anna@example.org"
    # Nur Zahlen plus Identität, keine Bildpfade/Ids im Warnungs-Vertrag:
    assert set(stand) <= {"id", "email", "image_views", "favorites",
                          "private_marks", "gesamt"}

    # Isolation: Bertils Zähler bleibt unberührt von Annas Bestand:
    resp_b = client.get(f"/admin/users/{bert_id}/marker")
    assert resp_b.status_code == 200
    assert resp_b.json()["gesamt"] == 1


def test_marker_zaehler_ohne_bestand_meldet_nullen(client):
    """Kein einziger Marker → EHRLICH Nullen (nicht None/leer), damit die
    Panel-Warnung beide Fälle sauber unterscheiden kann."""
    db_pfad = client.app.state.settings.db_path
    uid = als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                         is_admin=True, token="tok-admin")
    seed_marker_basis(db_pfad)

    stand = client.get(f"/admin/users/{uid}/marker").json()
    assert (stand["image_views"], stand["favorites"],
            stand["private_marks"], stand["gesamt"]) == (0, 0, 0, 0)


def test_marker_zaehler_gates_404(client):
    """Ohne Admin-Session, als Nicht-Admin und für unbekannte IDs →
    404 'Not Found' (Ratbarkeit ADR-0006, gleicher Körper wie eine
    unbekannte Route)."""
    from test_admin_panel import als_angemeldet as panel_angemeldet

    db_pfad = client.app.state.settings.db_path
    uid = seed_nutzer(db_pfad, "person@example.org")

    # Ohne Session:
    assert client.get(f"/admin/users/{uid}/marker").status_code == 404

    # Nicht-Admin-Session:
    panel_angemeldet(client, "klothilde@example.org", is_admin=False,
                     token="tok-klothilde")
    resp = client.get(f"/admin/users/{uid}/marker")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not Found"}

    # Admin, aber unbekannte ID:
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    assert client.get("/admin/users/424242/marker").status_code == 404


# ══════════ Seam (2): DELETE Variante (a) — Nutzer ohne Marker ══════════


def test_loeschen_variante_a_nutzer_weg_marker_bleiben(client):
    """marker_mit=0 (UND ohne Parameter = Default): die users-Zeile fällt,
    die DREI Marker-Tabellen bleiben ZEILENGENAU wie zuvor (bewusste
    Waisen, docs/adr/0013); die Geräteanbindung fällt mit dem Konto."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")

    for url_bauplan in ("mit-parameter", "ohne-parameter"):
        uid = seed_nutzer(db_pfad, "wanda@example.org")
        gerät_anlegen(db_pfad, uid, "tok-wanda")
        bilder = seed_marker_basis(db_pfad)
        seed_marker(db_pfad, uid, bilder, views=2, favoriten=1, private=1)

        url = (f"/admin/users/{uid}?marker_mit=0"
               if url_bauplan == "mit-parameter" else f"/admin/users/{uid}")
        resp = client.delete(url)
        assert resp.status_code == 200, url
        korpus = resp.json()
        assert korpus["id"] == uid
        assert korpus["geloescht"] is True
        assert korpus["marker_mit"] is False
        assert korpus["marker_entfernt"] == {"image_views": 0,
                                             "favorites": 0,
                                             "private_marks": 0}

        # Nutzer weg, Geräteanbindung weg:
        assert zaehle(db_pfad, "SELECT COUNT(*) FROM users WHERE id = ?",
                      (uid,)) == 0
        assert zaehle(db_pfad,
                      "SELECT COUNT(*) FROM devices WHERE user_id = ?",
                      (uid,)) == 0
        # Marker bleiben ZEILENGENAU:
        assert zaehle(db_pfad,
                      "SELECT COUNT(*) FROM image_views WHERE user_id = ?",
                      (uid,)) == 2
        assert zaehle(db_pfad,
                      "SELECT COUNT(*) FROM favorites WHERE user_id = ?",
                      (uid,)) == 1
        assert zaehle(db_pfad,
                      "SELECT COUNT(*) FROM private_marks WHERE marked_by = ?",
                      (uid,)) == 1


def test_variante_a_waisen_sind_traege_nicht_wiederbelebt(client):
    """Orphan-Entscheid (docs/adr/0013): nach Variante (a) hängen die
    verbliebenen Marker-Zeilen an keiner mehr sitzungsfähigen Zeile —
    ein WIEDERANLAUF derselben E-Mail (neues Konto) bekommt eine NEUE
    id und ERBT die Waisen NICHT (alle Zähler des neuen Kontos 0)."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    uid_alt = seed_nutzer(db_pfad, "comeback@example.org")
    gerät_anlegen(db_pfad, uid_alt, "tok-alt")
    client.cookies.set(COOKIE_NAME, "tok-admin")
    bilder = seed_marker_basis(db_pfad)
    seed_marker(db_pfad, uid_alt, bilder, views=2, favoriten=1, private=1)

    assert client.delete(
        f"/admin/users/{uid_alt}?marker_mit=0").status_code == 200

    # Wiederanlauf: neues Konto, gleiche E-Mail (als ADMIN abgefragt —
    # das neue Konto selbst ist rollenfremd):
    gerät_anlegen(db_pfad, seed_nutzer(db_pfad, "comeback@example.org"),
                  "tok-neu")
    client.cookies.set(COOKIE_NAME, "tok-admin")
    uid_neu = id_von(db_pfad, "comeback@example.org")
    assert uid_neu != uid_alt

    stand = client.get(f"/admin/users/{uid_neu}/marker").json()
    assert (stand["image_views"], stand["favorites"],
            stand["private_marks"]) == (0, 0, 0)

    # Die Waisen liegen mindestens testbar weiter (an der ALTEN id —
    # kein stiller Datenverlust, nur untätig bis zur DB-Pflege):
    assert zaehle(db_pfad,
                  "SELECT COUNT(*) FROM image_views WHERE user_id = ?",
                  (uid_alt,)) == 2


def test_loeschen_bekommt_nur_0_oder_1(client):
    """marker_mit außerhalb {0,1} → 422 (validierte zweiwertige Semantik,
    kein stiller Fallback) und NICHTS wird mutiert."""
    db_pfad = client.app.state.settings.db_path
    uid = als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                         is_admin=True, token="tok-admin")

    for wert in ("2", "-1"):
        resp = client.delete(f"/admin/users/{uid}?marker_mit={wert}")
        assert resp.status_code == 422, wert
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM users") == 1


# ══════════ Seam (3): DELETE Variante (b) — Nutzer + Marker ══════════


def test_loeschen_variante_b_entfernt_nutzer_und_seine_marker(client):
    """marker_mit=1: users-Zeile UND sämtliche Marker-Zeilen des Nutzers
    fallen; FREMDE Zeilen (anderer Nutzer) und die images-Zeilen selbst
    bleiben unangetastet (private_marks ist globales Bildmerkmal mit
    marked_by — sein Wegfall macht das Bild schlicht wieder öffentlich,
    niemals wird ein Bild gelöscht)."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    uid = seed_nutzer(db_pfad, "meister@example.org")
    gerät_anlegen(db_pfad, uid, "tok-meister")
    bilder = seed_marker_basis(db_pfad)
    seed_marker(db_pfad, uid, bilder, views=2, favoriten=1, private=1)
    bert_id = seed_nutzer(db_pfad, "bert@example.org")
    seed_marker(db_pfad, bert_id, bilder, views=1, favoriten=0, private=0)

    resp = client.delete(f"/admin/users/{uid}?marker_mit=1")
    assert resp.status_code == 200
    korpus = resp.json()
    assert korpus["geloescht"] is True
    assert korpus["marker_mit"] is True
    assert korpus["marker_entfernt"] == {"image_views": 2, "favorites": 1,
                                         "private_marks": 1}

    assert zaehle(db_pfad, "SELECT COUNT(*) FROM users WHERE id = ?",
                  (uid,)) == 0
    # Meisters Marker komplett weg:
    assert zaehle(db_pfad,
                  "SELECT COUNT(*) FROM image_views WHERE user_id = ?",
                  (uid,)) == 0
    assert zaehle(db_pfad,
                  "SELECT COUNT(*) FROM favorites WHERE user_id = ?",
                  (uid,)) == 0
    assert zaehle(db_pfad,
                  "SELECT COUNT(*) FROM private_marks WHERE marked_by = ?",
                  (uid,)) == 0
    # Berts Zeilen und der Bildbestand bleiben:
    assert zaehle(db_pfad,
                  "SELECT COUNT(*) FROM image_views WHERE user_id = ?",
                  (bert_id,)) == 1
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM images") == 3


def test_loeschen_variante_b_drei_markerquellen_am_selben_bild(client):
    """Views+Favorit+Privatmark auf DEMSELBEN Bild: Variante (b) räumt
    alle drei Zuordnungen ab; die images-Zeile selbst überlebt (räumlauf
    der Zuordnungszeilen, keine Kaskade in den Katalog)."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    uid = seed_nutzer(db_pfad, "meister@example.org")
    gerät_anlegen(db_pfad, uid, "tok-meister")
    bild = seed_marker_basis(db_pfad)[0]
    seed_marker(db_pfad, uid, [bild], views=1, favoriten=1, private=1)

    resp = client.delete(f"/admin/users/{uid}?marker_mit=1")
    assert resp.json()["marker_entfernt"] == {"image_views": 1,
                                              "favorites": 1,
                                              "private_marks": 1}
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM images WHERE id = ?",
                  (bild,)) == 1
    for tabelle, spalte in (("image_views", "user_id"),
                            ("favorites", "user_id"),
                            ("private_marks", "marked_by")):
        assert zaehle(db_pfad,
                      f"SELECT COUNT(*) FROM {tabelle} WHERE {spalte} = ?",
                      (uid,)) == 0


# ══════════ Seam (4): Letzter-Admin-Schutz + Statusfälle ══════════


def test_letzter_admin_kann_nicht_selbst_geloescht_werden(client):
    """DER einzige Admin kann sich (als einziger) nicht hart löschen —
    409 mit Key + Platzhalter (TB-23-Policy), das Panel bliebe sonst
    ohne Bediener. Genau das TB-19c-Muster von PUT /flags."""
    db_pfad = client.app.state.settings.db_path
    uid = als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                         is_admin=True, token="tok-admin")

    resp = client.delete(f"/admin/users/{uid}?marker_mit=0")
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["key"] == KEY_LETZTER_ADMIN
    assert detail["platzhalter"] == {"email": EMAIL_ADMIN}
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM users WHERE id = ?",
                  (uid,)) == 1


def test_zweiter_admin_ermoeglicht_hartloeschen(client):
    """Mit ZWEI Admins klappt das Hartlöschen DES ANDEREN; der übrig
    bleibende Admin bleibt bedienbar."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    kollege = seed_nutzer(db_pfad, "kollege@example.org", is_admin=True)

    resp = client.delete(f"/admin/users/{kollege}?marker_mit=1")
    assert resp.status_code == 200
    assert zaehle(db_pfad,
                  "SELECT COUNT(*) FROM users WHERE is_admin = 1") == 1
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM users WHERE id = ?",
                  (kollege,)) == 0


def test_gesperrter_nutzer_ist_loeschbar(client):
    """Sperren ist Primäraktion, aber gesperrte Konten dürfen über den
    Sonderpfad fallen (Semantik: gesperrt ≠ geschützt)."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    randalierer = seed_nutzer(db_pfad, "randalierer@example.org",
                              gesperrt=True)

    resp = client.delete(f"/admin/users/{randalierer}?marker_mit=1")
    assert resp.status_code == 200
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM users WHERE id = ?",
                  (randalierer,)) == 0


def test_pending_nutzer_ist_loeschbar_und_anfrage_bleibt(client):
    """Ein 'pending'-markierter Nutzer (Konto existiert, Anfrage offen)
    ist löschbar; die offene Zugangsanfrage (E-Mail-Ebene) bleibt
    bewusst bestehen — ihre Freigabe führt zum Wiederanlauf-Konto
    (docs/adr/0013)."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    wartender = seed_nutzer(db_pfad, "wartend@example.org")
    conn = verbinde(db_pfad)
    try:
        conn.execute("INSERT INTO pending_requests (email, requested_at,"
                     " status) VALUES (?, ?, 'pending')",
                     ("wartend@example.org", "2026-12-07T10:00:00+00:00"))
        conn.commit()
    finally:
        conn.close()

    assert client.delete(
        f"/admin/users/{wartender}?marker_mit=0").status_code == 200
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM users WHERE id = ?",
                  (wartender,)) == 0
    assert zaehle(db_pfad,
                  "SELECT COUNT(*) FROM pending_requests WHERE email = ?"
                  " AND status = 'pending'",
                  ("wartend@example.org",)) == 1


def test_loeschen_unbekannte_id_404(client):
    """Unbekannte ID → 404 'Not Found', nichts mutiert."""
    db_pfad = client.app.state.settings.db_path
    als_angemeldet(client, db_pfad, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    resp = client.delete("/admin/users/987654?marker_mit=1")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not Found"}
    assert zaehle(db_pfad, "SELECT COUNT(*) FROM users") == 1


# ══════════ Seam (5): i18n — Keyspace aller vier Sprachdateien ══════════


def test_loesch_keyspace_in_allen_vier_sprachen():
    """Neue FE-Texte leben SYNCHRON in de/de-ch/en/fr (Keymengen-Identität
    via bestehendem Schema-Test; hier Presence-Nagel wie bei TB-26b);
    der Letzter-Admin-Key (geteilt mit TB-19c) ist ebenfalls vertreten."""
    from test_i18n_json_schema import SPRACHEN, _flach, _lade

    for sprache in SPRACHEN:
        keys = set(_flach(_lade(sprache)))
        fehlen = (LOESCH_KEYS | {KEY_LETZTER_ADMIN}) - keys
        assert not fehlen, f"{sprache}.json fehlt: {sorted(fehlen)}"


# ══════════ Seam (6): Panel-Oberfläche (admin.html, bestehendes IIFE) ══════════


def benutzer_script_block(html: str) -> str:
    """Der SKRIPTBLOCK des TB-19b-Benutzerbereichs (Muster TB-19c)."""
    blöcke = html.split("<script")[1:]
    treffende = [block for block in blöcke
                 if "benutzer-tabellenkoerper" in block]
    assert len(treffende) == 1, (
        "Genau EIN Script-Block darf den Benutzerbereich bedienen "
        f"(gefunden: {len(treffende)})")
    return treffende[0]


def test_panel_hartloeschen_lebt_im_bestehenden_benutzer_iife(client):
    """Der Löschablauf ist im BESTEHENDEN TB-19b-IIFE verdrahtet: Knopf
    'Löschen' je Zeile, Zähler-Abruf VOR der Warnung (GET …/marker),
    Warnung mit {gesamt}-Zähler (keine Pfade/Ids), Checkbox 'Marker
    mitlöschen', DELETE mit marker_mit-Parameter, 409-Key-Auflösung."""
    als_angemeldet(client, client.app.state.settings.db_path, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    html = client.get("/admin").text
    block = benutzer_script_block(html)

    # Knopf + Handler-Zweig:
    assert '"loeschen"' in block and 'aktion === "loeschen"' in block
    # Zähler-Abruf VOR der Warnung (derselbe Endpoint wie Seam 1):
    assert "/marker" in block
    # Warnung mit ZAEHLER-Platzhalter statt Pfaden/Ids:
    assert "admin.users.loeschen.warnung" in block
    assert "{gesamt}" in block
    # Checkbox + DELETE-Zweig mit marker_mit:
    assert "admin.users.loeschen.marker_mit" in block
    assert '"DELETE"' in block
    assert "marker_mit=" in block
    # 409 (letzter Admin) löst denselben Key wie TB-19c auf:
    assert KEY_LETZTER_ADMIN in block
    # Bestätigung ist explizit (kein stiller Lauf):
    assert "admin.users.loeschen.bestaetigen" in block


def test_panel_loeschtexte_laufen_ueber_den_i18n_resolver(client):
    """Das Panel löst die Lösch-Texte über window.I18N auf (Sprachauswahl
    via app/i18n-Resolver, serverseitig gerendert) — mit deutschem
    Fallback, falls der Mechanismus nicht erreichbar ist."""
    als_angemeldet(client, client.app.state.settings.db_path, EMAIL_ADMIN,
                   is_admin=True, token="tok-admin")
    html = client.get("/admin").text
    block = benutzer_script_block(html)

    assert "window.I18N" in block
    # Sprachdatei wird dynamisch je Panel-Abruf gewählt (Resolver-Kette):
    assert "{{ sprache }}" in html or html.index("i18n.js") > -1
    # Fallback-Bausteine bleiben vorhanden (Resilienz):
    assert "Löschen" in block
