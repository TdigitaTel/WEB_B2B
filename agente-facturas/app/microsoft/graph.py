import requests
from urllib.parse import quote

BASE='https://graph.microsoft.com/v1.0'

class Graph:
    def __init__(self, auth): self.auth=auth

    def request(self, method, url, **kwargs):
        full = url if url.startswith('https://graph.microsoft.com/') else BASE + url
        response=requests.request(method, full, headers={'Authorization': 'Bearer '+self.auth.token(), **kwargs.pop('headers', {})}, timeout=60, **kwargs)
        response.raise_for_status()
        return response.json() if response.content else {}

    def pages(self, path):
        url=path
        while url:
            result=self.request('GET',url)
            yield from result.get('value',[])
            url=result.get('@odata.nextLink')

    def messages(self, mailbox):
        m=quote(mailbox,safe='')
        return self.pages(f'/users/{m}/mailFolders/inbox/messages?$select=id,subject,from,receivedDateTime,hasAttachments&$top=50&$orderby=receivedDateTime%20desc')

    def attachments(self, mailbox, message_id):
        m=quote(mailbox,safe=''); mid=quote(message_id,safe='')
        return self.pages(f'/users/{m}/messages/{mid}/attachments?$top=50')
