from hashlib import sha256

import pytest
from eda_toolkits.openroad.spef import read_spef_record, spef_index


@pytest.mark.parametrize(('newline', 'delimiter', 'declaration'), [
    (b'\n', ':', ''),
    (b'\r\n', '/', '*DELIMITER /\n'),
])
def test_spef_sparse_name_map_and_record_sections(tmp_path, newline, delimiter, declaration):
    node = f'*500{delimiter}A'
    internal = f'*10{delimiter}1'
    header = (declaration + '*C_UNIT 1 PF\n*NAME_MAP\n*500 u_buf\n*10 signal\n')
    record = (f'*D_NET *10 1.25\n*CONN\n*I {node} I *D BUF_X1\n'
              f'*CAP\n1 {node} 0.5\n2 {node} {internal} 0.75\n'
              f'*RES\n1 {node} {internal} 20.0\n*END\n')
    header_bytes = header.encode().replace(b'\n', newline)
    record_bytes = record.encode().replace(b'\n', newline)
    contents = header_bytes + record_bytes + newline.join([b'*D_NET *1 0', b'*END', b''])
    path = tmp_path / 'chip.spef'
    path.write_bytes(contents)

    index = spef_index(path, sha256(contents).hexdigest())
    assert index.offsets == {'signal': len(header_bytes), '*1': len(header_bytes + record_bytes)}
    assert index.stats()['name_map_entries'] == 2
    assert index.node_name(node) == f'u_buf{delimiter}A'
    assert index.node_name(internal) == f'signal{delimiter}1'
    assert index.node_name(f'*1{delimiter}1') == f'*1{delimiter}1'

    parsed, truncated, size = read_spef_record(path, index.offsets['signal'])
    assert not truncated
    assert size == len(record_bytes)
    assert parsed == {
        'total_capacitance': 1.25,
        'pins': [{'node': node, 'direction': 'I', 'cell_type': 'BUF_X1'}],
        'capacitors': [(1, node, None, 0.5), (2, node, internal, 0.75)],
        'resistors': [(1, node, internal, 20.0)],
        'malformed_lines': 0,
    }
