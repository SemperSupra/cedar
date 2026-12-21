"""Package-level SPDX 2.3 inventory, not claims about embedded binary components."""
from datetime import datetime, timezone
from importlib.metadata import distributions
import json
import os
import subprocess

profile = os.environ.get('CEDAR_PROFILE', 'unknown')
revision = os.environ.get('CEDAR_REVISION', 'unknown')
deb = subprocess.check_output(['dpkg-query','-W','-f=${Package}\t${Version}\n'],text=True)
items = [('deb', *line.split('\t',1)) for line in deb.splitlines()]
items += [('pypi', d.metadata['Name'], d.version) for d in distributions()]
packages=[]
relations=[]
for n, (ecosystem,name,version) in enumerate(sorted(set(items))):
    ident = f'SPDXRef-Package-{n}'
    packages.append({'SPDXID':ident,'name':name,'versionInfo':version,'downloadLocation':'NOASSERTION',
                     'filesAnalyzed':False,'licenseConcluded':'NOASSERTION','licenseDeclared':'NOASSERTION',
                     'copyrightText':'NOASSERTION','comment':f'{ecosystem} package-manager inventory'})
    relations.append({'spdxElementId':'SPDXRef-DOCUMENT','relationshipType':'DESCRIBES','relatedSpdxElement':ident})
print(json.dumps({'spdxVersion':'SPDX-2.3','dataLicense':'CC0-1.0','SPDXID':'SPDXRef-DOCUMENT',
                  'name':f'cedar-browser-{profile}-{revision}',
                  'documentNamespace':f'https://github.com/SemperSupra/cedar/spdx/{revision}/{profile}',
                  'creationInfo':{'created':datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                                  'creators':['Tool: Cedar package inventory 1']},
                  'packages':packages,'relationships':relations},indent=2))
