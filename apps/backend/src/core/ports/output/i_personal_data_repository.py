from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class IPersonalDataRepository(ABC):
    """Alle personenbezogenen Daten eines Nutzers außerhalb des Kontos selbst.

    Neue Tabelle mit Nutzerbezug? Dann gehört sie hier in beide Methoden.
    """

    @abstractmethod
    async def export(self, user_id: str) -> dict[str, list[dict[str, Any]]]:
        """Auskunft und Datenübertragbarkeit (DSGVO Art. 15/20), JSON-tauglich."""

    @abstractmethod
    async def erase(self, user_id: str) -> None:
        """Löschung (DSGVO Art. 17): persönliche Inhalte überschreiben.

        Käufe und Kündigungen bleiben als Belege erhalten.
        """
