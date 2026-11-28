"""Demo guionada de punta a punta en la terminal.

Cuenta ficticia y dinero simulado. El "agente" es un guion fijo (scenario.py):
todavía no hay un modelo de IA conectado. Lo real es el candado que decide.

    python demo.py                 aprobaciones según el guion
    python demo.py --interactive   apruebas tú
    python demo.py --live          precios de la API pública de Belo
    python -m webapp               la misma demo en el navegador
"""

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from belo_sim import PriceBook, SimBelo
from candado import AgentTools, AuditLog, Gate, Origin, Rules, Status
from candado.money import fmt
from scenario import STEPS, follow_up, prepare, propose

ROOT = Path(__file__).resolve().parent
START = datetime(2026, 11, 27, 20, 0, tzinfo=timezone(timedelta(hours=-5)))


def title(text: str) -> None:
    print(f"\n=== {text} ===")


def balances(bank: SimBelo) -> str:
    return " | ".join(fmt(v, c) for c, v in bank.balances().items())


def person(gate: Gate, proposal_id: str, scripted: bool, interactive: bool) -> None:
    record = gate.get(proposal_id)
    # Sigue pendiente si aparecieron advertencias nuevas: hay que volver a mirar.
    while record.status is Status.PENDING:
        code = record.approval_token()
        if interactive:
            yes = input(f"\n¿Apruebas {proposal_id}? [s/N] ").strip().lower() == "s"
        else:
            yes = scripted
            print(f"\n> La persona {'aprueba' if yes else 'rechaza'} {proposal_id} (guion)")
        if not yes:
            gate.reject(proposal_id)
            print(f"[{proposal_id}] RECHAZADO POR TI (no moví nada)")
            return
        record = gate.approve(proposal_id, code)
        print(gate.receipt(proposal_id, show_token=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Demo del candado con Belo simulado")
    parser.add_argument("--live", action="store_true", help="usar precios en vivo")
    parser.add_argument("--interactive", action="store_true", help="aprobar a mano")
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    prices = PriceBook.live() if options.live else PriceBook.from_snapshot()
    bank = SimBelo.demo(prices)
    began = time.monotonic()
    gate = Gate(
        bank,
        Rules.load(ROOT / "rules.demo.json"),
        clock=lambda: START + timedelta(seconds=time.monotonic() - began),
    )
    agent = AgentTools(gate, Origin.USER)
    reader = AgentTools(gate, Origin.EXTERNAL)  # sesión que lee documentos de terceros

    title("Cuenta ficticia, dinero simulado, agente guionado")
    print(f"Precios: {prices.source}")
    print(f"Saldo: {balances(bank)}")
    title("Tus reglas")
    for line in gate.rules.describe():
        print(f"- {line}")

    for number, step in enumerate(STEPS, start=1):
        title(f"{number}. {step.title}")
        print(step.story)
        for note in prepare(step, bank):
            print(note)
        if step.document:
            print(f"\n{step.document}\n")
        proposal_id = propose(step, agent, reader)
        print(gate.receipt(proposal_id, show_token=True))
        person(gate, proposal_id, step.scripted, options.interactive)  # solo si hace falta
        for note in follow_up(step, bank, reader, proposal_id):
            print(f"\n{note}")

    title("Cierre")
    print(f"Saldo: {balances(bank)}")
    counts = {}
    for record in gate.records():
        counts[record.status.value] = counts.get(record.status.value, 0) + 1
    print("Propuestas por estado: " + ", ".join(f"{status} {n}" for status, n in counts.items()))
    entries = gate.audit.entries()
    intact = "íntegra" if AuditLog.verify(entries) else "ALTERADA"
    print(f"Bitácora: {len(entries)} eventos, cadena {intact}.")


if __name__ == "__main__":
    main()
