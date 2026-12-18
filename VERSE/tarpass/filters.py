import math


PROPERTY_METRICS = {
    'qed', 'sa_score', 'logp', 'molecular_weight', 'tpsa', 'hbd', 'hba',
    'rotatable_bonds', 'heavy_atoms', 'heteroatoms', 'csp3', 'ring_count',
    'largest_ring', 'unusual_rings', 'fused_systems', 'lipinski_violations',
    'pains_alert', 'surechembl_alert', 'glaxo_alert', 'complete',
    'reference_similarity', 'scaffold_similarity',
    'exact_molecular_weight', 'molecular_volume', 'spiro_atoms', 'chiral_atoms',
    'all_common', 'heteroatom_ratio', 'flexibility', 'morgan_fragments',
    'bertz_ct', 'spacial_score', 'highly_fused', 'rings_in_fused_system',
    'unusual_ring_present', 'fused_ring_present', 'torsion_count',
}
POSE_METRICS = {
    'affinity', 'cnn_score', 'cnn_affinity', 'no_clashes', 'sucos',
    'shape_similarity', 'electrostatic_similarity', 'centroid_shift',
    'le_heavyatom', 'le_mw', 'matched_rate', 'fully_matched', 'volume',
}
METRICS = PROPERTY_METRICS | {f'{pose}.{key}' for pose in ('original', 'docked') for key in POSE_METRICS}
BOOLEAN_METRICS = {'complete', 'all_common', 'highly_fused', 'unusual_ring_present', 'fused_ring_present', 'pains_alert', 'surechembl_alert', 'glaxo_alert', 'no_clashes', 'fully_matched'}
FILTER_OPS = {'gt', 'lt', 'gte', 'lte', 'eq'}
DEFAULT_PREFILTERS = [
    {'metric': 'qed', 'op': 'gt', 'value': 0.4},
    {'metric': 'sa_score', 'op': 'lt', 'value': 5},
    {'metric': 'highly_fused', 'op': 'eq', 'value': 0},
]

_HIGHER = {
    'qed', 'reference_similarity', 'scaffold_similarity', 'cnn_score', 'cnn_affinity',
    'sucos', 'shape_similarity', 'electrostatic_similarity', 'matched_rate', 'le_heavyatom', 'le_mw',
}
_LOWER = {
    'affinity', 'sa_score', 'lipinski_violations', 'centroid_shift', 'bertz_ct', 'spacial_score',
    'unusual_rings',
}
_TRUE_PREFERRED = {'complete', 'all_common', 'no_clashes', 'fully_matched'}
_UNITS = {
    'molecular_weight': 'Da', 'exact_molecular_weight': 'Da', 'molecular_volume': 'Å³',
    'volume': 'Å³', 'tpsa': 'Å²', 'affinity': 'kcal/mol', 'centroid_shift': 'Å',
    'le_heavyatom': 'kcal/mol/heavy atom', 'le_mw': 'kcal/mol/Da',
}
_FORMULAS = {
    'le_heavyatom': 'abs(affinity) / heavy_atoms',
    'le_mw': 'abs(affinity) / exact_molecular_weight',
    'complete': 'len(Chem.GetMolFrags(mol)) == 1',
    'all_common': "all(atom.GetSymbol() in {'C', 'H', 'O', 'N', 'F', 'Cl', 'Br', 'I', 'P', 'S', 'B'} for atom in mol.GetAtoms())",
    'csp3': 'sp3_carbons / carbons if carbons else 0',
    'chiral_atoms': 'len(Chem.FindMolChiralCenters(mol, includeUnassigned=True))',
    'morgan_fragments': 'len(FP.GetSparseCountFingerprint(mol).GetNonzeroElements())',
    'spacial_score': 'SpacialScore.SPS(mol, normalize=True)',
    'heteroatom_ratio': 'heteroatoms / heavy_atoms',
    'flexibility': 'rotatable_bonds / max(1, heavy_atoms - 1 - rotatable_bonds)',
    'lipinski_violations': 'sum([molecular_weight > 500, logp > 5, hbd > 5, hba > 10])',
    'ring_count': 'len(rings)',
    'largest_ring': 'max(map(len, rings), default=0)',
    'fused_systems': 'len(fused_sizes)',
    'unusual_rings': 'sum(not 5 <= len(ring) <= 7 for ring in rings)',
    'unusual_ring_present': 'unusual_rings > 0',
    'fused_ring_present': 'fused_systems > 0',
    'highly_fused': 'max(fused_sizes, default=0) >= 3',
    'rings_in_fused_system': 'sum(fused_sizes)',
    'reference_similarity': 'max(Tanimoto(candidate_fp, reference_fp) for reference_fp in reference_fps)',
    'scaffold_similarity': 'max(Tanimoto(scaffold_fp, reference_fp) for reference_fp in reference_scaffold_fps)',
    'shape_similarity': '1 - ShapeTanimotoDist(uncharged_heavy_pose, uncharged_heavy_reference)',
    'electrostatic_similarity': '(cross_overlap / sqrt(self_overlap * reference_self_overlap) + 1) / 2',
    'sucos': 'clip(shape_overlap if isnan(feature_map_score) else (feature_map_score + shape_overlap) / 2, 0, 1)',
    'centroid_shift': 'norm(heavy_atom_centroid - reference_heavy_atom_centroid)',
    'matched_rate': 'sum(matched) / len(matched)',
    'fully_matched': 'all(matched)',
}
_APPLICABILITY = {
    'le_heavyatom': 'Only computed when affinity < 0; null otherwise',
    'le_mw': 'Only computed when affinity < 0; null otherwise',
    'reference_similarity': 'Requires a reference dataset',
    'scaffold_similarity': 'Requires nonempty candidate and reference scaffolds in a reference dataset',
    'molecular_volume': 'Requires an input or generated conformer',
    'cnn_score': 'Requires a Gnina CNNscore for this pose',
    'cnn_affinity': 'Requires a Gnina CNNaffinity for this pose',
    'sucos': 'Requires a 3D reference ligand in the same coordinate frame',
    'shape_similarity': 'Requires a 3D reference ligand in the same coordinate frame',
    'centroid_shift': 'Requires a 3D reference ligand in the same coordinate frame',
    'electrostatic_similarity': 'Requires a 3D reference ligand, MMFF charges and nonzero self-overlaps',
    'matched_rate': 'Requires key interaction rules',
    'fully_matched': 'Requires key interaction rules',
}


def _metric_info(key):
    name = key.split('.')[-1]
    boolean = name in BOOLEAN_METRICS
    if boolean:
        direction = 'true_is_better' if name in _TRUE_PREFERRED else 'false_is_better'
    elif name in _HIGHER:
        direction = 'higher_is_better'
    elif name in _LOWER:
        direction = 'lower_is_better'
    else:
        direction = 'neutral'
    applicability = _APPLICABILITY.get(name)
    if not applicability and name in POSE_METRICS:
        applicability = 'Requires an original 3D pose' if key.startswith('original.') else 'Requires a redocked pose'
    return {
        'label': key.replace('_', ' ').replace('.', ' / ').title(),
        'type': 'boolean' if boolean else 'number',
        'unit': _UNITS.get(name, ''),
        'direction': direction,
        'formula': _FORMULAS.get(name),
        'applicability': applicability,
    }


METRIC_INFO = {key: _metric_info(key) for key in METRICS}


def validate_filters(filters, *, pre=False):
    if not isinstance(filters, list) or len(filters) > 100:
        raise ValueError('filters must be a list of at most 100 conditions')
    allowed = PROPERTY_METRICS if pre else METRICS
    bounds = {}
    for rule in filters:
        if not isinstance(rule, dict) or set(rule) != {'metric', 'op', 'value'}:
            raise ValueError('Each filter requires metric, op, value')
        if not isinstance(rule['metric'], str) or not isinstance(rule['op'], str) or rule['metric'] not in allowed or rule['op'] not in FILTER_OPS:
            raise ValueError('Unsupported filter metric or operator')
        if not isinstance(rule['value'], (int, float)) or not math.isfinite(rule['value']):
            raise ValueError('Filter value must be finite')
        if rule['metric'].split('.')[-1] in BOOLEAN_METRICS:
            if rule['op'] != 'eq' or rule['value'] not in (0, 1):
                raise ValueError('Boolean filters require eq and a value of 0 or 1')
            continue
        if isinstance(rule['value'], bool):
            raise ValueError('Numeric filters require a numeric threshold')
        lower, upper = bounds.get(rule['metric'], ((-math.inf, False), (math.inf, False)))
        value, op = rule['value'], rule['op']
        if op in {'gt', 'gte', 'eq'}:
            lower = max(lower, (value, op == 'gt'))
        if op in {'lt', 'lte', 'eq'}:
            upper = min(upper, (value, op != 'lt'))
        bounds[rule['metric']] = lower, upper
        if lower[0] > upper[0] or (lower[0] == upper[0] and (lower[1] or not upper[1])):
            raise ValueError('Filter lower bound must not exceed upper bound or exclude the same endpoint')
    return filters


def metric_value(row, key):
    value = row.get('metrics', {})
    for part in key.split('.'):
        value = value.get(part) if isinstance(value, dict) else None
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None
def failed_filters(row, filters):
    failed = []
    for rule in filters:
        value = metric_value(row, rule['metric'])
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            failed.append(rule['metric'])
            continue
        threshold = rule['value']
        passed = {'gt': value > threshold, 'lt': value < threshold, 'gte': value >= threshold, 'lte': value <= threshold, 'eq': value == threshold}[rule['op']]
        if not passed:
            failed.append(rule['metric'])
    return failed
