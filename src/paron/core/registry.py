"""Tanınan cihaz kayıt defteri, tek seferlik eşleştirme ve misafir izolasyonu."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterable, Sequence

from paron.core.db import Database, utc_now_iso
from paron.core.models import (
    VALID_IDENTITY_KINDS,
    ConnectedDevice,
    DetectedDevice,
    DeviceIdentity,
    DeviceRecord,
    DeviceSnapshot,
)

_DEVICE_COLS = (
    "id, display_name, manufacturer, model, trusted, created_at, last_seen_at, notes"
)


def _validate_identity(identity: DeviceIdentity) -> DeviceIdentity:
    if identity.kind not in VALID_IDENTITY_KINDS:
        allowed = ", ".join(sorted(VALID_IDENTITY_KINDS))
        raise ValueError(f"Geçersiz kimlik türü '{identity.kind}'. İzin verilenler: {allowed}")
    clean_value = identity.value.strip()
    if not clean_value:
        raise ValueError("Cihaz kimlik değeri boş olamaz.")
    return DeviceIdentity(
        kind=identity.kind,
        value=clean_value,
        first_seen_at=identity.first_seen_at,
        last_seen_at=identity.last_seen_at,
    )


def _merge_detected(existing: DetectedDevice, incoming: DetectedDevice) -> DetectedDevice:
    seen: dict[tuple[str, str], DeviceIdentity] = {(i.kind, i.value): i for i in existing.identities}
    for item in incoming.identities:
        seen.setdefault((item.kind, item.value), item)
    battery = existing.battery_level if existing.battery_level is not None else incoming.battery_level
    return DetectedDevice(
        identities=tuple(seen.values()),
        suggested_name=existing.suggested_name or incoming.suggested_name,
        manufacturer=existing.manufacturer or incoming.manufacturer,
        model=existing.model or incoming.model,
        channels=existing.channels | incoming.channels,
        adb_authorized=existing.adb_authorized and incoming.adb_authorized,
        battery_level=battery,
    )


class DeviceRegistry:
    """Yalnızca kullanıcı onaylı cihazları ana listede tutan kayıt servisi."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def _load_identities_map(
        self,
        conn: sqlite3.Connection,
        device_ids: Sequence[str] | None = None,
    ) -> dict[str, tuple[DeviceIdentity, ...]]:
        if device_ids is not None and not device_ids:
            return {}
        if device_ids is None:
            rows = conn.execute(
                "SELECT device_id, kind, value, first_seen_at, last_seen_at "
                "FROM device_identities ORDER BY id ASC;"
            ).fetchall()
        else:
            placeholders = ", ".join("?" for _ in device_ids)
            rows = conn.execute(
                f"SELECT device_id, kind, value, first_seen_at, last_seen_at "
                f"FROM device_identities WHERE device_id IN ({placeholders}) ORDER BY id ASC;",
                tuple(device_ids),
            ).fetchall()

        grouped: dict[str, list[DeviceIdentity]] = {}
        for r in rows:
            grouped.setdefault(r["device_id"], []).append(
                DeviceIdentity(r["kind"], r["value"], r["first_seen_at"], r["last_seen_at"])
            )
        return {dev_id: tuple(items) for dev_id, items in grouped.items()}

    def _row_to_record(
        self, row: sqlite3.Row, identities: tuple[DeviceIdentity, ...]
    ) -> DeviceRecord:
        return DeviceRecord(
            id=row["id"],
            display_name=row["display_name"],
            manufacturer=row["manufacturer"],
            model=row["model"],
            trusted=bool(row["trusted"]),
            created_at=row["created_at"],
            last_seen_at=row["last_seen_at"],
            notes=row["notes"],
            identities=identities,
        )

    def _get_device_in_conn(self, conn: sqlite3.Connection, device_id: str) -> DeviceRecord | None:
        row = conn.execute(
            f"SELECT {_DEVICE_COLS} FROM devices WHERE id = ?;", (device_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_record(row, self._load_identities_map(conn, [device_id]).get(device_id, ()))

    def list_trusted_devices(self) -> list[DeviceRecord]:
        """Veritabanında `trusted=1` olarak kayıtlı tüm cihazları döner."""
        with self._db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_DEVICE_COLS} FROM devices WHERE trusted = 1 "
                "ORDER BY LOWER(display_name) ASC, created_at ASC;"
            ).fetchall()
            id_map = self._load_identities_map(conn, [r["id"] for r in rows])
            return [self._row_to_record(r, id_map.get(r["id"], ())) for r in rows]

    def get_device(self, device_id: str) -> DeviceRecord | None:
        """Kimliğiyle tek bir cihaz kaydını döner."""
        with self._db.connection() as conn:
            return self._get_device_in_conn(conn, device_id)

    def find_by_identities(self, identities: Iterable[DeviceIdentity]) -> DeviceRecord | None:
        """Verilen kimliklerden herhangi biriyle eşleşen tanınan cihazı döner."""
        pairs = [(item.kind, item.value.strip()) for item in identities if item.value.strip()]
        if not pairs:
            return None
        with self._db.connection() as conn:
            for kind, value in pairs:
                row = conn.execute(
                    "SELECT d.id FROM devices d JOIN device_identities di ON di.device_id = d.id "
                    "WHERE d.trusted = 1 AND di.kind = ? AND di.value = ?;",
                    (kind, value),
                ).fetchone()
                if row is not None:
                    return self._get_device_in_conn(conn, row["id"])
        return None

    def classify_detected(self, detected: Sequence[DetectedDevice]) -> DeviceSnapshot:
        """Algılanan cihazları tanınan (bağlı/çevrimdışı) ve misafir olarak ayırır."""
        now = utc_now_iso()
        with self._db.transaction() as conn:
            trusted_rows = conn.execute(
                f"SELECT {_DEVICE_COLS} FROM devices WHERE trusted = 1 "
                "ORDER BY LOWER(display_name) ASC, created_at ASC;"
            ).fetchall()
            dev_ids = [r["id"] for r in trusted_rows]
            id_map = self._load_identities_map(conn, dev_ids)

            identity_to_device = {
                (ident.kind, ident.value): dev_id
                for dev_id, idents in id_map.items()
                for ident in idents
            }

            matched_detected: dict[str, DetectedDevice] = {}
            guests: list[DetectedDevice] = []
            for item in detected:
                matched_id = next(
                    (identity_to_device.get((i.kind, i.value.strip())) for i in item.identities if identity_to_device.get((i.kind, i.value.strip())) is not None),
                    None,
                )
                if matched_id is None:
                    guests.append(item)
                    continue
                prev = matched_detected.get(matched_id)
                matched_detected[matched_id] = _merge_detected(prev, item) if prev else item
                conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?;", (now, matched_id))
                for ident in item.identities:
                    conn.execute(
                        "UPDATE device_identities SET last_seen_at = ? "
                        "WHERE device_id = ? AND kind = ? AND value = ?;",
                        (now, matched_id, ident.kind, ident.value.strip()),
                    )

            updated_id_map = self._load_identities_map(conn, dev_ids) if matched_detected else id_map
            connected: list[ConnectedDevice] = []
            offline: list[DeviceRecord] = []
            for row in trusted_rows:
                dev_id = row["id"]
                if dev_id in matched_detected:
                    fresh = conn.execute(
                        f"SELECT {_DEVICE_COLS} FROM devices WHERE id = ?;", (dev_id,)
                    ).fetchone()
                    rec = self._row_to_record(fresh, updated_id_map.get(dev_id, ()))
                    connected.append(ConnectedDevice(device=rec, detected=matched_detected[dev_id]))
                else:
                    offline.append(self._row_to_record(row, updated_id_map.get(dev_id, ())))

        return DeviceSnapshot(
            trusted_connected=tuple(connected),
            trusted_offline=tuple(offline),
            guest_detected=tuple(guests),
        )

    def pair_device(self, detected: DetectedDevice, display_name: str | None = None) -> DeviceRecord:
        """Misafir bir cihazı tek seferlik eşleştirme ile tanınan cihazlara ekler."""
        if not detected.identities:
            raise ValueError("Eşleştirilecek cihaz en az bir kimliğe sahip olmalıdır.")
        clean_identities = [_validate_identity(item) for item in detected.identities]
        resolved_name = (
            (display_name or "").strip()
            or detected.suggested_name.strip()
            or f"{detected.manufacturer} {detected.model}".strip()
            or "Android Cihaz"
        )
        now = utc_now_iso()

        with self._db.transaction() as conn:
            existing_ids: set[str] = set()
            for ident in clean_identities:
                row = conn.execute(
                    "SELECT device_id FROM device_identities WHERE kind = ? AND value = ?;",
                    (ident.kind, ident.value),
                ).fetchone()
                if row is not None:
                    existing_ids.add(row["device_id"])

            if len(existing_ids) > 1:
                raise ValueError("Algılanan kimlikler birden fazla farklı kayıtlı cihazla çakışıyor.")

            if len(existing_ids) == 1:
                device_id = next(iter(existing_ids))
                conn.execute(
                    "UPDATE devices SET display_name = ?, manufacturer = ?, model = ?, "
                    "trusted = 1, last_seen_at = ? WHERE id = ?;",
                    (resolved_name, detected.manufacturer.strip(), detected.model.strip(), now, device_id),
                )
            else:
                device_id = str(uuid.uuid4())
                conn.execute(
                    "INSERT INTO devices(id, display_name, manufacturer, model, trusted, "
                    "created_at, last_seen_at, notes) VALUES (?, ?, ?, ?, 1, ?, ?, '');",
                    (device_id, resolved_name, detected.manufacturer.strip(), detected.model.strip(), now, now),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO device_profiles(device_id, overrides_json, updated_at) "
                    "VALUES (?, '{}', ?);",
                    (device_id, now),
                )

            for ident in clean_identities:
                conn.execute(
                    "INSERT INTO device_identities(device_id, kind, value, first_seen_at, last_seen_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(kind, value) DO UPDATE SET last_seen_at = excluded.last_seen_at;",
                    (device_id, ident.kind, ident.value, now, now),
                )
            record = self._get_device_in_conn(conn, device_id)
            assert record is not None
            return record

    def attach_identity(self, device_id: str, identity: DeviceIdentity) -> DeviceRecord:
        """Mevcut tanınan bir cihaza ek bir kanal kimliği bağlar."""
        clean_ident = _validate_identity(identity)
        now = utc_now_iso()
        with self._db.transaction() as conn:
            if self._get_device_in_conn(conn, device_id) is None:
                raise ValueError(f"Kayıtlı cihaz bulunamadı: '{device_id}'")
            owner = conn.execute(
                "SELECT device_id FROM device_identities WHERE kind = ? AND value = ?;",
                (clean_ident.kind, clean_ident.value),
            ).fetchone()
            if owner is not None and owner["device_id"] != device_id:
                raise ValueError(f"Bu kimlik zaten başka bir cihaza bağlı: {clean_ident.kind}={clean_ident.value}")
            conn.execute(
                "INSERT INTO device_identities(device_id, kind, value, first_seen_at, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(kind, value) DO UPDATE SET last_seen_at = excluded.last_seen_at;",
                (device_id, clean_ident.kind, clean_ident.value, now, now),
            )
            conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?;", (now, device_id))
            record = self._get_device_in_conn(conn, device_id)
            assert record is not None
            return record

    def rename_device(self, device_id: str, new_name: str) -> DeviceRecord:
        """Tanınan bir cihazın görünen adını günceller."""
        clean_name = new_name.strip()
        if not clean_name:
            raise ValueError("Cihaz adı boş olamaz.")
        with self._db.transaction() as conn:
            cur = conn.execute("UPDATE devices SET display_name = ? WHERE id = ?;", (clean_name, device_id))
            if cur.rowcount == 0:
                raise ValueError(f"Kayıtlı cihaz bulunamadı: '{device_id}'")
            record = self._get_device_in_conn(conn, device_id)
            assert record is not None
            return record

    def update_notes(self, device_id: str, notes: str) -> DeviceRecord:
        """Tanınan bir cihazın kullanıcı notlarını günceller."""
        with self._db.transaction() as conn:
            cur = conn.execute("UPDATE devices SET notes = ? WHERE id = ?;", (notes, device_id))
            if cur.rowcount == 0:
                raise ValueError(f"Kayıtlı cihaz bulunamadı: '{device_id}'")
            record = self._get_device_in_conn(conn, device_id)
            assert record is not None
            return record

    def update_hardware_info(self, device_id: str, manufacturer: str, model: str) -> None:
        """Cihazın üretici ve model bilgisini boş olmayan değerlerle günceller."""
        updates: list[str] = []
        params: list[str] = []
        if clean_mfg := manufacturer.strip():
            updates.append("manufacturer = ?")
            params.append(clean_mfg)
        if clean_mdl := model.strip():
            updates.append("model = ?")
            params.append(clean_mdl)
        if not updates:
            return
        params.append(device_id)
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE devices SET {', '.join(updates)} WHERE id = ?;", tuple(params))

    def forget_device(self, device_id: str) -> bool:
        """Cihazı ve bağlı tüm kimlik/profil kayıtlarını siler (yeniden misafir olur)."""
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM devices WHERE id = ?;", (device_id,)).rowcount > 0


__all__ = ["DeviceRegistry"]
