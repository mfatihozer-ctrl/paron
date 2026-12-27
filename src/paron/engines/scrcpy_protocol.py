"""Saf Python `scrcpy 2.6.1` ikili protokol kodlayıcı/çözücü ve koordinat dönüşümü."""

from __future__ import annotations

import struct

# scrcpy 2.6.1 kontrol mesaj tipleri (host -> device)
TYPE_INJECT_KEYCODE = 0
TYPE_INJECT_TEXT = 1
TYPE_INJECT_TOUCH_EVENT = 2
TYPE_INJECT_SCROLL_EVENT = 3
TYPE_BACK_OR_SCREEN_ON = 4
TYPE_SET_DISPLAY_POWER = 10
TYPE_SET_SCREEN_POWER_MODE = TYPE_SET_DISPLAY_POWER

# Android KeyEvent eylemleri
AKEY_EVENT_ACTION_DOWN = 0
AKEY_EVENT_ACTION_UP = 1

# Android MotionEvent eylemleri
AMOTION_EVENT_ACTION_DOWN = 0
AMOTION_EVENT_ACTION_UP = 1
AMOTION_EVENT_ACTION_MOVE = 2

# Android MotionEvent fare/işaretçi düğme maskeleri
AMOTION_EVENT_BUTTON_PRIMARY = 1
AMOTION_EVENT_BUTTON_SECONDARY = 2
AMOTION_EVENT_BUTTON_TERTIARY = 4

# scrcpy sanal işaretçi kimlikleri (64-bit signed int)
POINTER_ID_MOUSE = -1
POINTER_ID_GENERIC_FINGER = -2

# Yaygın Android tuş kodları
KEYCODE_HOME = 3
KEYCODE_BACK = 4
KEYCODE_0 = 7
KEYCODE_1 = 8
KEYCODE_2 = 9
KEYCODE_3 = 10
KEYCODE_4 = 11
KEYCODE_5 = 12
KEYCODE_6 = 13
KEYCODE_7 = 14
KEYCODE_8 = 15
KEYCODE_9 = 16
KEYCODE_VOLUME_UP = 24
KEYCODE_VOLUME_DOWN = 25
KEYCODE_POWER = 26
KEYCODE_ENTER = 66
KEYCODE_DEL = 67
KEYCODE_APP_SWITCH = 187
KEYCODE_WAKEUP = 224
DIGIT_KEYCODES: dict[str, int] = {str(d): KEYCODE_0 + d for d in range(10)}

# scrcpy ekran güç modları (scrcpy 2.6.1 boolean 0/1)
SCREEN_POWER_MODE_OFF = 0
SCREEN_POWER_MODE_NORMAL = 1

# Video akışı sabitleri
DEVICE_META_SIZE = 64
CODEC_META_SIZE = 12
FRAME_HEADER_SIZE = 12

_PACKET_FLAG_CONFIG = 1 << 63
_PACKET_FLAG_KEY_FRAME = 1 << 62
_PACKET_PTS_MASK = (1 << 62) - 1

_KEYCODE_STRUCT = struct.Struct(">BBiii")
_TEXT_HEADER_STRUCT = struct.Struct(">BI")
_TOUCH_STRUCT = struct.Struct(">BBqiiHHHII")
_SCROLL_STRUCT = struct.Struct(">BiiHHhhI")
_POWER_MODE_STRUCT = struct.Struct(">BB")
_CODEC_META_STRUCT = struct.Struct(">III")
_FRAME_HEADER_STRUCT = struct.Struct(">QI")


def _clamp_u16(value: int) -> int:
    return max(0, min(0xFFFF, int(value)))


def _clamp_coord(value: int, screen_dim: int) -> int:
    if screen_dim > 0:
        return max(0, min(screen_dim - 1, int(value)))
    return max(0, int(value))


def _float_to_u16fp(value: float) -> int:
    if value <= 0.0:
        return 0
    if value >= 1.0:
        return 0xFFFF
    return max(0, min(0xFFFF, int(round(value * 0xFFFF))))


def _float_to_i16fp(value: float) -> int:
    if value >= 1.0:
        return 0x7FFF
    if value <= -1.0:
        return -0x8000
    return max(-0x8000, min(0x7FFF, int(round(value * 0x8000))))


def encode_keycode_event(action: int, keycode: int, repeat: int = 0, metastate: int = 0) -> bytes:
    """`INJECT_KEYCODE` (14 bayt) mesajını big-endian olarak kodlar."""
    return _KEYCODE_STRUCT.pack(
        TYPE_INJECT_KEYCODE, action & 0xFF, int(keycode), int(repeat), int(metastate)
    )


def encode_text_event(text: str) -> bytes:
    """`INJECT_TEXT` (`>BI` + UTF-8 baytları) mesajını kodlar."""
    encoded = text.encode("utf-8")
    return _TEXT_HEADER_STRUCT.pack(TYPE_INJECT_TEXT, len(encoded)) + encoded


def encode_touch_event(
    action: int,
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    pointer_id: int = POINTER_ID_GENERIC_FINGER,
    pressure: float = 1.0,
    action_button: int = AMOTION_EVENT_BUTTON_PRIMARY,
    buttons: int = AMOTION_EVENT_BUTTON_PRIMARY,
) -> bytes:
    """`INJECT_TOUCH_EVENT` (scrcpy 2.6.1, 32 bayt) mesajını kodlar."""
    safe_w, safe_h = _clamp_u16(screen_w), _clamp_u16(screen_h)
    pressure_u16 = 0 if action == AMOTION_EVENT_ACTION_UP else _float_to_u16fp(pressure)
    return _TOUCH_STRUCT.pack(
        TYPE_INJECT_TOUCH_EVENT,
        action & 0xFF,
        int(pointer_id),
        _clamp_coord(x, safe_w),
        _clamp_coord(y, safe_h),
        safe_w,
        safe_h,
        pressure_u16,
        int(action_button) & 0xFFFFFFFF,
        int(buttons) & 0xFFFFFFFF,
    )


def encode_scroll_event(
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    hscroll: float,
    vscroll: float,
    buttons: int = 0,
) -> bytes:
    """`INJECT_SCROLL_EVENT` (scrcpy 2.6.1, 21 bayt) mesajını kodlar."""
    safe_w, safe_h = _clamp_u16(screen_w), _clamp_u16(screen_h)
    return _SCROLL_STRUCT.pack(
        TYPE_INJECT_SCROLL_EVENT,
        _clamp_coord(x, safe_w),
        _clamp_coord(y, safe_h),
        safe_w,
        safe_h,
        _float_to_i16fp(hscroll),
        _float_to_i16fp(vscroll),
        int(buttons) & 0xFFFFFFFF,
    )


def encode_back_or_screen_on(action: int) -> bytes:
    """`BACK_OR_SCREEN_ON` (2 bayt) mesajını kodlar."""
    return _POWER_MODE_STRUCT.pack(TYPE_BACK_OR_SCREEN_ON, action & 0xFF)


def encode_screen_power_mode(screen_on: bool) -> bytes:
    """`SET_DISPLAY_POWER` (2 bayt) mesajını kodlar."""
    mode = SCREEN_POWER_MODE_NORMAL if screen_on else SCREEN_POWER_MODE_OFF
    return _POWER_MODE_STRUCT.pack(TYPE_SET_DISPLAY_POWER, mode)


def parse_codec_meta(data: bytes) -> tuple[int, int, int]:
    """12 baytlık codec metadata başlığını `(codec_id, width, height)` olarak çözer."""
    if len(data) != CODEC_META_SIZE:
        raise ValueError(f"Geçersiz codec metadata uzunluğu: {len(data)}")
    codec_id, width, height = _CODEC_META_STRUCT.unpack(data)
    return int(codec_id), int(width), int(height)


def parse_frame_header(data: bytes) -> tuple[int, bool, bool, int]:
    """12 baytlık kare başlığını `(pts, is_config, is_keyframe, packet_size)` olarak çözer."""
    if len(data) != FRAME_HEADER_SIZE:
        raise ValueError(f"Geçersiz kare başlığı uzunluğu: {len(data)}")
    pts_and_flags, packet_size = _FRAME_HEADER_STRUCT.unpack(data)
    return (
        int(pts_and_flags & _PACKET_PTS_MASK),
        bool(pts_and_flags & _PACKET_FLAG_CONFIG),
        bool(pts_and_flags & _PACKET_FLAG_KEY_FRAME),
        int(packet_size),
    )


def map_widget_to_device_coords(
    wx: float, wy: float, widget_w: int, widget_h: int, video_w: int, video_h: int
) -> tuple[int, int] | None:
    """Aspect-ratio korumalı widget koordinatını cihaz `(x, y)` piksellerine dönüştürür."""
    if widget_w <= 0 or widget_h <= 0 or video_w <= 0 or video_h <= 0:
        return None
    scale = min(widget_w / video_w, widget_h / video_h)
    draw_w, draw_h = video_w * scale, video_h * scale
    offset_x, offset_y = (widget_w - draw_w) / 2.0, (widget_h - draw_h) / 2.0
    if wx < offset_x or wx >= offset_x + draw_w or wy < offset_y or wy >= offset_y + draw_h:
        return None
    dx = max(0, min(video_w - 1, int((wx - offset_x) / scale)))
    dy = max(0, min(video_h - 1, int((wy - offset_y) / scale)))
    return dx, dy


__all__ = [
    "AKEY_EVENT_ACTION_DOWN", "AKEY_EVENT_ACTION_UP",
    "AMOTION_EVENT_ACTION_DOWN", "AMOTION_EVENT_ACTION_MOVE", "AMOTION_EVENT_ACTION_UP",
    "AMOTION_EVENT_BUTTON_PRIMARY", "AMOTION_EVENT_BUTTON_SECONDARY",
    "AMOTION_EVENT_BUTTON_TERTIARY",
    "CODEC_META_SIZE", "DEVICE_META_SIZE", "DIGIT_KEYCODES", "FRAME_HEADER_SIZE",
    "KEYCODE_0", "KEYCODE_1", "KEYCODE_2", "KEYCODE_3", "KEYCODE_4",
    "KEYCODE_5", "KEYCODE_6", "KEYCODE_7", "KEYCODE_8", "KEYCODE_9",
    "KEYCODE_APP_SWITCH", "KEYCODE_BACK", "KEYCODE_DEL", "KEYCODE_ENTER",
    "KEYCODE_HOME", "KEYCODE_POWER", "KEYCODE_VOLUME_DOWN", "KEYCODE_VOLUME_UP",
    "KEYCODE_WAKEUP",
    "POINTER_ID_GENERIC_FINGER", "POINTER_ID_MOUSE",
    "SCREEN_POWER_MODE_NORMAL", "SCREEN_POWER_MODE_OFF",
    "TYPE_BACK_OR_SCREEN_ON", "TYPE_INJECT_KEYCODE", "TYPE_INJECT_SCROLL_EVENT", "TYPE_INJECT_TEXT",
    "TYPE_INJECT_TOUCH_EVENT", "TYPE_SET_DISPLAY_POWER", "TYPE_SET_SCREEN_POWER_MODE",
    "encode_back_or_screen_on", "encode_keycode_event", "encode_screen_power_mode", "encode_scroll_event",
    "encode_text_event", "encode_touch_event", "map_widget_to_device_coords",
    "parse_codec_meta", "parse_frame_header",
]
