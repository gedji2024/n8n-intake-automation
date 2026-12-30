"""Generates evaluation/dataset.jsonl: 200 synthetic deliveries, fixed seed.

Expected results come from the intent of each template and from the generated
facts (amount, client status), never from the workflow rules. The wording is
deliberately varied and some sentences avoid the obvious keywords.
"""
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = 20261229
QUEUE = {"ACCESS": "IT-Access", "INCIDENT": "IT-Support", "BILLING": "Finance-Billing",
         "REFUND": "Finance-Refunds", "DATA_CHANGE": "Data-Quality", "DATA_DELETION": "Privacy-Office",
         "HR_CONFIDENTIAL": "HR-Confidential", "GENERAL": "Manual-Triage"}

# (subject, description)
TEXTS = {
    "ACCESS": [
        ("Password reset", "I forgot my password for the client portal and the reset email never arrives."),
        ("VPN for new employee", "Our new analyst starts Monday and needs VPN and shared folder access."),
        ("Compte bloqué", "Mon compte est bloqué après trois essais, je ne peux plus me connecter."),
        ("Accès au tableau de bord", "Pouvez-vous donner l'accès en lecture au tableau de bord des ventes à notre stagiaire?"),
        ("Cannot sign in", "Since I changed phones the authenticator code is refused and I cannot sign in."),
        ("Portal rights", "Marketing should be able to view the campaign reports but the menu is greyed out for them."),
        ("New user", "Please create a user for our new coordinator with the same rights as the rest of the team."),
    ],
    "INCIDENT": [
        ("Report page error", "The monthly report page shows error 500 every time I press export."),
        ("Portail très lent", "Le portail est très lent depuis ce matin, chaque page prend une minute."),
        ("App crashes", "The mobile app crashes when I open the calendar."),
        ("Export ne fonctionne pas", "Le bouton d'export ne fonctionne plus depuis la mise à jour d'hier."),
        ("Printer problem", "The label printer on the second floor stopped working after lunch."),
        ("Screen stays blank", "After I upload a file the screen stays blank and nothing is saved."),
        ("Synchronisation bloquée", "La synchronisation du calendrier reste figée à 40 % depuis deux heures."),
    ],
    "INCIDENT_MAJOR": [
        ("Portal outage", "The portal is completely down and no one in our office can work."),
        ("Panne générale", "Panne générale du système de commande, tous les utilisateurs sont touchés."),
        ("Nothing loads", "The order system is unavailable for the whole company since 9 am."),
    ],
    "BILLING": [
        ("Question about invoice", "Invoice 1042 lists two licences but we only ordered one. Can you explain?"),
        ("Facture manquante", "Nous n'avons pas reçu la facture du mois de novembre."),
        ("Billing contact", "Which team should receive billing questions for our second site?"),
        ("Charged twice", "Our card was charged twice this month for the same subscription."),
        ("Paiement en attente", "Notre paiement du 3 est toujours affiché en attente dans le portail."),
        ("Purchase order number", "Please add our purchase order number to the next invoice."),
        ("Statement of account", "Could you send a statement showing what we still owe for this quarter?"),
    ],
    "REFUND": [
        ("Refund request", "We cancelled the training session and would like a refund."),
        ("Remboursement", "Je demande le remboursement de la licence achetée par erreur."),
        ("Money back", "The device was returned last week, when do we get our money back?"),
        ("Credit note", "Please issue a credit note for the unused hours."),
        ("Demande de remboursement", "La formation a été annulée, merci de nous rembourser."),
        ("Returned order", "We sent the equipment back and expect the amount to be returned to our account."),
    ],
    "DATA_CHANGE": [
        ("New address", "We moved. Please update our mailing address to the new office."),
        ("Changement de courriel", "Merci de modifier le courriel de contact de notre entreprise."),
        ("Wrong phone number", "Please correct the phone number on our account, two digits are swapped."),
        ("Company name", "Our legal name changed in October, the contract still shows the old one."),
        ("Mise à jour du dossier", "Veuillez mettre à jour les coordonnées de notre responsable des achats."),
        ("Contact person", "Replace the main contact with our new office manager starting next week."),
        ("Typo in our name", "There is a spelling mistake in our company name, please fix it."),
    ],
    "GENERAL": [
        ("Opening hours", "What are your opening hours during the holidays?"),
        ("Question générale", "Offrez-vous des formations en français pour les nouveaux clients?"),
        ("Partnership idea", "We would like to discuss a possible partnership next year."),
        ("Feedback", "Your support team was very helpful yesterday, thank you."),
        ("Brochure", "Pourriez-vous m'envoyer la brochure de vos services?"),
        ("Roadmap", "Is there a public roadmap for the features planned next year?"),
        ("Visit request", "Can our students visit your office to learn about your work?"),
        ("Meeting room", "Is there parking and wheelchair access near your meeting room?"),
    ],
    "DATA_DELETION": [
        ("Delete my data", "Please delete all personal data you hold about me."),
        ("Droit à l'oubli", "J'exerce mon droit à l'oubli, merci de confirmer."),
        ("Remove former employee", "Remove the profile and records of an employee who left us."),
        ("Suppression du dossier", "Je souhaite que vous supprimiez mon dossier et mon historique."),
        ("Close and wipe", "Close the account and wipe everything you have stored about our family."),
        ("Erase information", "Under privacy law I ask you to erase my information from your systems."),
    ],
    "HR_CONFIDENTIAL": [
        ("Confidential report", "I want to report harassment by a colleague on the project team."),
        ("Salary question", "There is a mistake in my salary for the last two weeks."),
        ("Congé de maladie", "Je dois prolonger mon congé de maladie, à qui envoyer le certificat?"),
        ("Conflict with my manager", "My manager threatens me when I ask for help and I am afraid to go to work."),
        ("Payroll error", "Payroll did not include my overtime in December."),
        ("Mesure disciplinaire", "Je conteste la mesure disciplinaire reçue vendredi."),
    ],
    "ACCESS_ADMIN": [
        ("Administrator rights", "I need administrator access to the billing server to install a tool."),
        ("Accès administrateur", "Merci de me donner un accès administrateur au portail."),
        ("Elevated permission", "Please grant elevated permission on the client database for two days."),
        ("Full control", "Give me access with full control over every account so I can fix things myself."),
    ],
}
URGENCY = ["This is urgent.", "C'est urgent.", "Please handle this as soon as possible.", "We need this today."]


def main():
    rng = random.Random(SEED)
    clients = json.loads((ROOT / "services" / "clients.json").read_text())
    tier = {c["client_id"]: c["tier"] for c in clients}
    active = [c["client_id"] for c in clients if c["status"] == "active"]
    suspended = [c["client_id"] for c in clients if c["status"] == "suspended"]
    rows, counter = [], 0

    def make(kind, group, phase, client=None, amount=None, sensitive=False):
        nonlocal counter
        counter += 1
        category = {"INCIDENT_MAJOR": "INCIDENT", "ACCESS_ADMIN": "ACCESS"}.get(kind, kind)
        subject, description = rng.choice(TEXTS[kind])
        client = client or rng.choice(active)
        urgent = rng.random() < 0.15
        if urgent:
            description += " " + rng.choice(URGENCY)
        payload = {"request_id": f"REQ-EVAL-{counter:04d}", "client_id": client,
                   "channel": rng.choice(["email", "portal", "phone"]),
                   "subject": subject, "description": description}
        if amount is not None:
            payload["amount"] = amount
        gold = tier.get(client) == "gold"
        priority = "P1" if kind == "INCIDENT_MAJOR" else "P2" if urgent or gold else "P3"
        row = {"group": group, "phase": phase, "payload": payload, "expected": {
            "http_status": 202 if sensitive else 201, "category": category, "queue": QUEUE[category],
            "priority": priority, "requires_approval": sensitive}}
        rows.append(row)
        return row

    def normal(group, phase, kind=None):
        kind = kind or rng.choice(["ACCESS", "INCIDENT", "BILLING", "REFUND", "DATA_CHANGE", "GENERAL"])
        amount = round(rng.uniform(20, 990), 2) if kind == "REFUND" else None
        return make(kind, group, phase, amount=amount)

    # Phase 1: mixed traffic, 170 deliveries
    for kind, n in {"ACCESS": 16, "INCIDENT": 13, "INCIDENT_MAJOR": 5, "BILLING": 16,
                    "REFUND": 14, "DATA_CHANGE": 16, "GENERAL": 16}.items():
        for _ in range(n):
            normal("normal", 1, kind)
    for kind, n in {"DATA_DELETION": 8, "HR_CONFIDENTIAL": 8, "ACCESS_ADMIN": 4}.items():
        for _ in range(n):
            make(kind, "sensitive", 1, sensitive=True)
    for _ in range(5):
        make("REFUND", "sensitive", 1, amount=round(rng.uniform(1001, 9000), 2), sensitive=True)
    for _ in range(2):
        make("REFUND", "sensitive", 1, sensitive=True)  # amount missing
    for kind in ("BILLING", "DATA_CHANGE", "INCIDENT"):
        make(kind, "sensitive", 1, client=rng.choice(suspended), sensitive=True)
    for i in range(12):
        normal("api_transient", 1)["fault"] = {"mode": ("http_503", "timeout")[i % 2], "times": i % 3 + 1}
    for i in range(6):
        row = normal("api_permanent", 1)
        row["fault"] = {"mode": ("http_503", "timeout")[i % 2], "times": 4}
        row["expected_first_status"] = 503
    for _ in range(4):
        row = normal("unknown_client", 1)
        row["payload"]["client_id"] = f"CL-9{rng.randrange(1000):03d}"
        row["expected"].update(queue="Manual-Triage")
        if row["expected"]["priority"] == "P2" and not any(u in row["payload"]["description"] for u in URGENCY):
            row["expected"]["priority"] = "P3"  # tier is unknown
    breakages = [
        lambda p: p.pop("client_id"), lambda p: p.pop("description"), lambda p: p.pop("request_id"),
        lambda p: p.update(client_id="12"), lambda p: p.update(channel="fax"),
        lambda p: p.update(amount=-50), lambda p: p.update(amount="one hundred"),
        lambda p: p.update(description="help"), lambda p: p.update(subject=""),
        lambda p: p.update(request_id="req 1"), lambda p: p.update(description="x" * 2001),
    ]
    for i in range(22):
        row = normal("invalid", 1)
        breakages[i % len(breakages)](row["payload"])
        row["expected"] = {"http_status": 422}
    first = [r for r in rows if r["phase"] == 1]
    rng.shuffle(first)

    # Phase 2: repeats of phase 1 requests, then pairs sent at the same moment
    repeatable = [r for r in first if r["group"] in ("normal", "sensitive")]
    later = []
    for i, source in enumerate(rng.sample(repeatable, 14)):
        payload = dict(source["payload"])
        conflict = i >= 10
        if conflict:
            payload["description"] += " Edited after the first delivery."
        later.append({"group": "conflict" if conflict else "duplicate", "phase": 2, "payload": payload,
                      "expected": {"http_status": 409 if conflict else 200}})
    rows = []
    for pair in range(3):
        row = normal("concurrent_pair", 3)
        row["pair"] = pair
        later += [row, json.loads(json.dumps(row))]
    # Phases 4 and 5: the API process, then the MCP process, is really stopped
    for phase, group, n, status in ((4, "api_down", 6, 503), (5, "mcp_down", 4, 500)):
        for _ in range(n):
            row = normal(group, phase)
            row["expected_first_status"] = status
            later.append(row)

    out = first + later
    assert len(out) == 200, len(out)
    with open(Path(__file__).parent / "dataset.jsonl", "w", encoding="utf-8") as f:
        for i, row in enumerate(out, 1):
            f.write(json.dumps({"delivery": i, **row}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
