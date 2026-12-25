"""Adresse qui envoie les offres d'une source par email, vers la boîte lue par emailBackend."""
import pytest

from app.alert_email import valider


def test_adresse_nettoyee():
    assert valider("  Recruiting@JobAlerts.BureauVeritas.com ") == "recruiting@jobalerts.bureauveritas.com"


def test_plusieurs_adresses():
    assert (
        valider(" Recruiting@JobAlerts.BureauVeritas.com, alertes@jobs.bureauveritas.com ; recruiting@jobalerts.bureauveritas.com ")
        == "recruiting@jobalerts.bureauveritas.com, alertes@jobs.bureauveritas.com"
    )


def test_vide_retire_l_adresse():
    assert valider("") == ""
    assert valider("   ") == ""
    assert valider(None) is None


@pytest.mark.parametrize(
    "brut",
    ["pas-une-adresse", "a@", "@exemple.fr", "a@b", "a b@exemple.fr", "https://jobs.exemple.com"],
)
def test_adresse_refusee(brut):
    with pytest.raises(ValueError, match="adresse email"):
        valider(brut)
