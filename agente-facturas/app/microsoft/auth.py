import msal

class GraphAuth:
    def __init__(self, settings):
        self.app = msal.ConfidentialClientApplication(settings.client_id, authority=f'https://login.microsoftonline.com/{settings.tenant_id}', client_credential=settings.client_secret)

    def token(self):
        result = self.app.acquire_token_for_client(scopes=['https://graph.microsoft.com/.default'])
        if 'access_token' not in result:
            raise RuntimeError(f"Error de autenticación: {result.get('error', 'desconocido')}")
        return result['access_token']
