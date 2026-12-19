class PermanentError(Exception):
    """Erreur qui ne se résoudra pas en réessayant (PDF corrompu, document supprimé...)."""


class CancelledError(Exception):
    """Le traitement a été annulé ou le bâtiment supprimé pendant l'exécution."""
