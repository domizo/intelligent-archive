"""Check the v1 result schema and actual MCP input schemas. Requires jsonschema 4.x for validation only."""
import argparse
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator as Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'crates/aiarc-mcp/tests'))
from stdio import client


def check(binary):
    schema = json.loads((ROOT / 'spec/ai-access.schema.json').read_text())
    Validator.check_schema(schema)
    output = Validator(schema)
    fixture = ROOT / 'fixtures/basic-0.1.aiarc'
    with client(binary, [fixture]) as rpc:
        tools = rpc.request('tools/list', {})['result']['tools']
        inputs = {tool['name']: Validator(tool['inputSchema']) for tool in tools}
        for tool in tools:
            Validator.check_schema(tool['inputSchema'])
        auth = {'archive_id': rpc.call('list_archives', {})['archives'][0]['archive_id']}
        source = dict(auth, file_id=2)
        literal = dict(auth, query='hello', mode='literal', allow_scan=True, filters={'prefix':'docs'})
        calls = [('get_bootstrap',auth), ('search',literal), ('read_text',dict(source,offset=0,max_bytes=5)),
                 ('read_range',dict(source,offset=0,length=5)), ('get_context',dict(literal,level='L3'))]
        for name, args in calls:
            inputs[name].validate(args)
            output.validate(rpc.call(name,args))
        rejected = [('search',dict(literal,filters={})), ('get_context', dict(literal,filters={},level='L3')),
                    ('get_metadata',dict(source,path='docs/a.txt')), ('read_text',{'file_id':2}),
                    ('read_range',dict(source,offset=0,length=512<<10))]
        for name,args in rejected:
            assert not inputs[name].is_valid(args), name
            rpc.call(name,args,reject=True)
    return {'schema_dialect': '2020-12', 'tool_input_schemas': len(inputs),
            'real_results_validated': len(calls), 'schema_and_server_rejections': len(rejected)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    print(json.dumps(check(parser.parse_args().binary.resolve(strict=True))))
