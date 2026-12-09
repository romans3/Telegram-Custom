import logging
import voluptuous as vol

from homeassistant.components.notify import (
    ATTR_DATA,
    ATTR_TITLE,
    BaseNotificationService,
    PLATFORM_SCHEMA,
)
import homeassistant.helpers.config_validation as cv

_LOGGER = logging.getLogger(__name__)

CONF_CHAT_ID = "chat_id"

PLATFORM_SCHEMA = PLATFORM_SCHEMA.extend({
    vol.Required(CONF_CHAT_ID): cv.positive_int,
})


def get_service(hass, config, discovery_info=None):
    return TelegramAdvancedService(hass, config[CONF_CHAT_ID])


class TelegramAdvancedService(BaseNotificationService):
    def __init__(self, hass, chat_id: int):
        self._hass = hass
        self._chat_id = chat_id

    # -------------------------
    # Helper: estrazione URL media
    # -------------------------
    @staticmethod
    def _extract_url(item):
        if isinstance(item, list) and item:
            if isinstance(item[0], dict):
                return item[0].get("url")
            if isinstance(item[0], str):
                return item[0]
        if isinstance(item, dict):
            return item.get("url")
        if isinstance(item, str):
            return item
        return None

    # -------------------------
    # Helper: identifica il tipo di media
    # -------------------------
    @staticmethod
    def _detect_media(data: dict):
        media_map = {
            "photo": "send_photo",
            "video": "send_video",
            "document": "send_document",
            "animation": "send_animation",
            "audio": "send_audio",
            "media_group": "send_media_group",
        }
        for key, service in media_map.items():
            if key in data:
                return key, service
        return None, "send_message"

    # -------------------------
    # AUTO-DETECT DELLA FORMATTAZIONE
    # -------------------------
    def detect_format(self, text: str):
        """Heuristica semplice: se c'è HTML, usa html, altrimenti markdown."""
        if not isinstance(text, str):
            return "markdown"

        if "<b>" in text or "<i>" in text or "<u>" in text or "<a " in text:
            return "html"

        return "markdown"

    # -------------------------
    # Escape avanzato per MarkdownV2
    # -------------------------
    def escape_md2(self, text: str):
        if not isinstance(text, str):
            return text

        # Caratteri che vanno sempre escapati in MarkdownV2
        escape_chars = r"_*[]()~`>#+-=|{}.!\\"
        for c in escape_chars:
            text = text.replace(c, "\\" + c)

        # Newline in modo sicuro
        text = text.replace("\n", "\\n")

        return text

    # -------------------------
    # Conversione Markdown "sporco" → HTML safe
    # -------------------------
    @staticmethod
    def md_to_html(text: str):
        if not isinstance(text, str):
            return text
        text = text.replace("*", "")
        text = text.replace("_", "")
        text = text.replace("`", "")
        return text

    # -------------------------
    # Split dei messaggi troppo lunghi
    # -------------------------
    @staticmethod
    def split_message(text: str, max_len: int = 4000):
        if not text:
            return [""]
        return [text[i:i + max_len] for i in range(0, len(text), max_len)]

    # -------------------------
    # Invio come "documento" logico → in realtà testo (fallback sicuro)
    # -------------------------
    async def send_as_document(self, text: str, caption: str = ""):
        """
        Fallback forte: invece di usare send_document (che ora ha schema rigido),
        inviamo semplicemente il testo via send_message, eventualmente spezzato.
        """
        full_text = caption + "\n" + text if caption else text

        # Se troppo lungo, riusa lo stesso meccanismo di split
        if isinstance(full_text, str) and len(full_text) > 4000:
            chunks = self.split_message(full_text, max_len=4000)
            for part in chunks:
                try:
                    await self._hass.services.async_call(
                        "telegram_bot",
                        "send_message",
                        {
                            "chat_id": self._chat_id,
                            "message": part,
                        },
                        blocking=False,
                    )
                except Exception as e:
                    _LOGGER.error("TelegramAdvanced: error sending document-like fallback chunk: %s", e)
            return

        try:
            await self._hass.services.async_call(
                "telegram_bot",
                "send_message",
                {
                    "chat_id": self._chat_id,
                    "message": full_text,
                },
                blocking=False,
            )
        except Exception as e:
            _LOGGER.error("TelegramAdvanced: error sending document-like fallback: %s", e)

    # -------------------------
    # FALLBACK semplice a send_message
    # -------------------------
    async def _send_fallback_text(self, message):
        await self._hass.services.async_call(
            "telegram_bot",
            "send_message",
            {
                "chat_id": self._chat_id,
                "message": message,
            },
            blocking=False,
        )

    # -------------------------
    # Metodo principale
    # -------------------------
    async def async_send_message(self, message="", **kwargs):
        data = kwargs.get(ATTR_DATA) or {}
        title = kwargs.get(ATTR_TITLE)

        # -------------------------
        # PARSE MODE (con auto-detect se non specificato)
        # -------------------------
        if "parse_mode" in data:
            pm = str(data["parse_mode"]).lower()
            if pm in ["html", "markdown", "markdownv2", "plain_text"]:
                parse_mode = pm
            else:
                parse_mode = "markdown"
        else:
            # Usa l'heuristica sul contenuto (già minuscolo)
            parse_mode = self.detect_format(message or title or "")

        # -------------------------
        # COSTRUZIONE TITOLO
        # -------------------------
        title_md = ""
        title_html = ""
        title_md2 = ""

        if title:
            if parse_mode == "markdown":
                title_md = f"*{title}*"

            elif parse_mode == "html":
                clean = self.md_to_html(title)
                title_html = f"<b>{clean}</b>"

            elif parse_mode == "markdownv2":
                safe = self.escape_md2(title)
                title_md2 = f"*{safe}*"

        # -------------------------
        # Base payload
        # -------------------------
        service_data = {
            "chat_id": self._chat_id,
            "parse_mode": parse_mode,
        }

        media_key, service_to_call = self._detect_media(data)

        # -------------------------
        # MEDIA GROUP
        # -------------------------
        if media_key == "media_group":
            items = data.get("media_group", [])
            media_payload = []

            for item in items:
                url = self._extract_url(item)
                if not url:
                    continue

                media_type = item.get("type", "photo")
                caption = item.get("caption", message)

                if parse_mode == "markdown" and title_md:
                    caption = f"{title_md}\n{caption}"
                elif parse_mode == "html" and title_html:
                    caption = f"{title_html}\n{caption}"
                elif parse_mode == "markdownv2" and title_md2:
                    caption = f"{title_md2}\n{self.escape_md2(caption)}"

                media_payload.append({
                    "type": media_type,
                    "media": url,
                    "caption": caption if media_type == "photo" else None,
                })

            service_data = {
                "chat_id": self._chat_id,
                "media": media_payload,
                "parse_mode": parse_mode,
            }

        # -------------------------
        # MEDIA SINGOLO
        # -------------------------
        elif media_key:
            item = data.get(media_key)
            url = self._extract_url(item)

            if not url:
                _LOGGER.warning(
                    "TelegramAdvanced: media key '%s' without valid URL, fallback to text",
                    media_key
                )
                return await self._send_fallback_text(message)

            # Recupera CAPTION e VERIFY_SSL dal dict/list se presenti
            verify_ssl = None
            if isinstance(item, list) and item and isinstance(item[0], dict):
                caption_raw = item[0].get("caption", message)
                verify_ssl = item[0].get("verify_ssl")
            elif isinstance(item, dict):
                caption_raw = item.get("caption", message)
                verify_ssl = item.get("verify_ssl")
            else:
                caption_raw = message

            # Applica parse_mode e titolo
            if parse_mode == "markdown" and title_md:
                caption = f"{title_md}\n{caption_raw}"

            elif parse_mode == "html" and title_html:
                caption = f"{title_html}\n{caption_raw}"

            elif parse_mode == "markdownv2" and title_md2:
                caption = f"{title_md2}\n{self.escape_md2(caption_raw)}"

            else:
                caption = caption_raw

            # Costruzione payload
            service_data["url"] = url
            service_data["caption"] = caption
            if verify_ssl is not None:
                service_data["verify_ssl"] = verify_ssl
            service_data.pop("message", None)

        # -------------------------
        # SOLO TESTO
        # -------------------------
        else:
            if parse_mode == "markdown" and title_md:
                message = f"{title_md}\n{message}"
            elif parse_mode == "html" and title_html:
                message = f"{title_html}\n{message}"
            elif parse_mode == "markdownv2" and title_md2:
                message = f"{title_md2}\n{self.escape_md2(message)}"

            # Auto-split se troppo lungo
            if isinstance(message, str) and len(message) > 4000:
                chunks = self.split_message(message, max_len=4000)
                for part in chunks:
                    try:
                        await self._hass.services.async_call(
                            "telegram_bot",
                            "send_message",
                            {
                                "chat_id": self._chat_id,
                                "message": part,
                                "parse_mode": parse_mode,
                            },
                            blocking=False,
                        )
                    except Exception as e:
                        _LOGGER.error("TelegramAdvanced: error sending split message: %s", e)
                        await self.send_as_document(message, caption=title or "")
                return

            service_data["message"] = message

        # -------------------------
        # Pass-through altri parametri
        # -------------------------
        for key, value in data.items():
            if key not in ["photo", "video", "document", "animation", "audio", "media_group"]:
                service_data[key] = value

        # -------------------------
        # Supporto INLINE KEYBOARD
        # -------------------------
        if "inline_keyboard" in data:
            service_data["inline_keyboard"] = data["inline_keyboard"]

        # -------------------------
        # SUPPORTO REPLY_MARKUP COMPLETO (ma solo dove ha senso)
        # -------------------------
        reply_markup = data.get("reply_markup")

        if reply_markup:
            # INLINE KEYBOARD: ok per tutti i servizi
            if "inline_keyboard" in reply_markup:
                service_data["inline_keyboard"] = reply_markup["inline_keyboard"]

            # Le altre opzioni di keyboard SOLO per send_message
            if service_to_call == "send_message":
                if "keyboard" in reply_markup:
                    service_data["keyboard"] = reply_markup["keyboard"]
                    service_data["resize_keyboard"] = reply_markup.get("resize_keyboard", True)
                    service_data["one_time_keyboard"] = reply_markup.get("one_time_keyboard", False)
                    service_data["selective"] = reply_markup.get("selective", False)

                if reply_markup.get("remove_keyboard"):
                    service_data["remove_keyboard"] = True

                if reply_markup.get("force_reply"):
                    service_data["force_reply"] = True
                    service_data["selective"] = reply_markup.get("selective", False)

                if "callback_data" in reply_markup:
                    service_data["callback_data"] = reply_markup["callback_data"]

        # -------------------------
        # Invio con fallback avanzato
        # -------------------------
        try:
            await self._hass.services.async_call(
                "telegram_bot",
                service_to_call,
                service_data,
                blocking=False,
            )
        except Exception as e:
            _LOGGER.error("TelegramAdvanced: error sending via %s: %s", service_to_call, e)
            await self.send_as_document(service_data.get("message") or message, caption=title or "")