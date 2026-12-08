from contextlib import contextmanager
from hashlib import sha256
from sqlalchemy import text
from app.core.config import get_settings
from app.core.errors import problem
from app.biometric.api_client.client import BiometricApiClient
from app.biometric.api_client.config import ApiConfig
from app.biometric.api_client.errors import BiometricApiError
from app.core.identifiers import (
    is_valid_institutional_identifier,
    normalize_institutional_identifier,
)


class BiometricService:
    def __init__(self, client=None):
        if client:
            self.client, self.config = client, client.config
            return
        settings = get_settings()
        try:
            self.config = ApiConfig(settings.biometric_api_url, settings.biometric_api_token.get_secret_value(),
                settings.biometric_api_timeout, settings.biometric_device_id)
        except ValueError:
            raise problem('biometric_invalid_configuration', 'Configure el cliente HTTPS biométrico.') from None
        self.client = BiometricApiClient(self.config)

    @contextmanager
    def device_lock(self, engine):
        key = int.from_bytes(sha256(self.config.url.encode()).digest()[:8], 'big', signed=True)
        with engine.connect() as connection:
            locked = connection.scalar(text('SELECT pg_try_advisory_lock(:key)'), {'key':key})
            connection.commit()
            if not locked:
                raise problem('biometric_busy', 'Existe una operación biométrica activa.', 409)
            try:
                yield
            finally:
                connection.execute(text('SELECT pg_advisory_unlock(:key)'), {'key':key})
                connection.commit()

    def status(self):
        health = self.client.health()
        try:
            info = self.client.get_device()
        except BiometricApiError as exc:
            if exc.code != 'biometric_device_unreachable':
                raise
            info = {}
        connected = bool(info.get('connected'))
        return dict(connected=connected, api_available=health.get('status')=='ok', device_connected=connected,
            device_id=self.config.device_id, model=info.get('device_name'), serial=info.get('serial_number'),
            platform=info.get('platform'), firmware=info.get('firmware_version'), users_count=None,
            transport=info.get('transport'))

    def download(self, start_date, end_date):
        return self.client.download_attendance(from_date=start_date.isoformat(), to_date=end_date.isoformat())

    def users(self):
        return self.client.get_users()

    def photo(self, document_number):
        """Recupera la fotografia; si el reloj guardo espacios, usa el user_id original."""
        normalized = normalize_institutional_identifier(document_number)
        if not is_valid_institutional_identifier(normalized):
            raise problem(
                'biometric_document_number_required',
                'El documento es obligatorio para recuperar la fotografia.',
                422,
            )
        try:
            return self.client.get_photo(normalized)
        except BiometricApiError as exc:
            if exc.code not in {'biometric_photo_not_found', 'biometric_user_not_found'}:
                raise
            device_ids = self._device_user_ids_for_normalized(normalized)
            if len(device_ids) > 1:
                raise problem(
                    'biometric_user_ambiguous',
                    'Varios usuarios del dispositivo comparten el mismo identificador normalizado.',
                    409,
                )
            if len(device_ids) == 1:
                return self.client.get_photo(device_ids[0])
            raise

    def _device_user_ids_for_normalized(self, normalized: str) -> list[str]:
        users = self.users()
        matches = []
        for user in users:
            user_id = user.get('user_id') if isinstance(user, dict) else getattr(user, 'user_id', None)
            if user_id is None:
                continue
            original = str(user_id)
            if normalize_institutional_identifier(original) == normalized:
                matches.append(original)
        return sorted(set(matches))
