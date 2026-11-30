"""Deterministic, database-derived texts (summaries and results are never written by the LLM)."""


def _price(b: dict) -> str:
    return b.get("price_label") or str(b.get("price"))


def booking_summary(b: dict) -> str:
    return (
        "*Resumen de tu reserva*\n"
        f"• Servicio: {b['service']['name']} ({b['service']['duration_minutes']} min)\n"
        f"• Profesional: {b['professional']['name']}\n"
        f"• Sucursal: {b['branch']['name']}"
        + (f" — {b['branch']['address']}" if b["branch"].get("address") else "")
        + "\n"
        f"• Fecha: {b['label']}\n"
        f"• Precio: {_price(b)} (se paga en el local)\n"
        "¿Confirmas la reserva?"
    )


def reschedule_summary(current: dict, new: dict) -> str:
    prof = (
        "" if new["professional"]["name"] == current["professional"]["name"] else f" con {new['professional']['name']}"
    )
    return (
        f"*Cambio de hora — reserva {current['code']}*\n"
        f"• Servicio: {current['service']['name']}\n"
        f"• Antes: {current['label']}\n"
        f"• Ahora: {new['label']}{prof}\n"
        "¿Confirmas el cambio?"
    )


def cancellation_summary(current: dict, fee: int, policies: dict) -> str:
    warn = (
        (
            f"\n⚠️ Faltan menos de {policies['cancel_min_hours']} h: aplica un cargo de "
            f"{policies['late_cancel_fee_pct']}% del servicio."
        )
        if fee
        else ""
    )
    return (
        f"*Cancelar reserva {current['code']}*\n"
        f"• {current['service']['name']} — {current['label']}\n"
        f"• Profesional: {current['professional']['name']}{warn}\n"
        "¿Confirmas la cancelación?"
    )


def booking_confirmed(b: dict, email_required: bool) -> str:
    email = (
        "\nTe enviamos la confirmación por email con el evento para tu calendario." if b["client"].get("email") else ""
    )
    return (
        f"✅ *¡Reserva confirmada!* Código *{b['code']}*\n"
        f"• {b['service']['name']} con {b['professional']['name']}\n"
        f"• {b['label']} en {b['branch']['name']}"
        + (f" ({b['branch']['address']})" if b["branch"].get("address") else "")
        + email
    )


def rescheduled(b: dict) -> str:
    return f"✅ Listo, tu reserva *{b['code']}* quedó para el {b['label']} con {b['professional']['name']}."


def cancelled(b: dict) -> str:
    fee = ""
    if b.get("cancellation_fee"):
        fee = f"\nSegún nuestra política se aplica un cargo de ${b['cancellation_fee']:,}".replace(",", ".") + "."
    return f"Tu reserva *{b['code']}* ({b['label']}) quedó cancelada.{fee}"


def services_text(services: list[dict]) -> str:
    if not services:
        return "Por ahora no hay servicios disponibles para reservar."
    lines, cat = [], None
    for s in services:
        if s["category"] != cat:
            cat = s["category"]
            lines.append(f"\n*{cat}*")
        lines.append(f"• {s['name']} — {s['price_label']} ({s['duration_minutes']} min)")
    return "Estos son nuestros servicios:" + "\n".join(lines)


def bookings_text(rows: list[dict]) -> str:
    if not rows:
        return "No tienes reservas próximas."
    return "Tus próximas reservas:\n" + "\n".join(
        f"• *{b['code']}* — {b['service']['name']}, {b['label']} ({b['branch']['name']})" for b in rows
    )
