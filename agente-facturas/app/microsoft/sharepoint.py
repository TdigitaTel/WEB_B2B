from urllib.parse import quote

class SharePoint:
    def __init__(self, graph, settings):
        self.graph=graph
        self.settings=settings
        self._drive_id=None

    def drive_id(self):
        if self._drive_id: return self._drive_id
        s=self.settings
        site=self.graph.request('GET',f'/sites/{s.sharepoint_host}:{s.sharepoint_site_path}')
        drives=self.graph.request('GET',f"/sites/{site['id']}/drives")['value']
        match=next((d for d in drives if d['name'].casefold()==s.sharepoint_library.casefold()),None)
        if not match: raise ValueError('Biblioteca SharePoint no encontrada')
        self._drive_id=match['id']; return self._drive_id

    def ensure_folder(self, path):
        drive=quote(self.drive_id(),safe='')
        parent='root'
        for part in path.split('/'):
            if not part: continue
            children=self.graph.request('GET',f'/drives/{drive}/items/{parent}/children?$select=id,name,folder&$top=200')
            found=next((c for c in children.get('value',[]) if c['name'].casefold()==part.casefold() and 'folder' in c),None)
            if not found:
                found=self.graph.request('POST',f'/drives/{drive}/items/{parent}/children',json={'name':part,'folder':{},'@microsoft.graph.conflictBehavior':'fail'})
            parent=found['id']
        return parent

    def upload(self, folder, name, data):
        if len(data)>4*1024*1024: raise ValueError('Archivo >4MB: implementar upload session antes de activar')
        parent=self.ensure_folder(folder)
        drive=quote(self.drive_id(),safe='')
        return self.graph.request('PUT',f'/drives/{drive}/items/{parent}:/{quote(name,safe="")}:/content',data=data,headers={'Content-Type':'application/octet-stream'})
