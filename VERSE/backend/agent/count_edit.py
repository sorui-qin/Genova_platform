"""Verify routed count operands against user text and saved settings. Receipts require a separate whole-command proof."""
import re
import unicodedata
from copy import deepcopy
from fractions import Fraction
from functools import lru_cache

from genova_runtime.generation_settings import COUNT_LIMITS

_VERB = r'(?:改成|改为|改到|调成|调为|调到|调整为|调整到|设成|设为|设置为|换成|变成|降到|降为|减到|减少到|增加到|提高到|降低到|加到)'
_SHORT_COMMAND = re.compile(rf'{_VERB}\s*(\d{{1,6}})\s*(?:个|条|只)')
_PATTERNS = (
    re.compile(rf'(?:生成)?(?:数量|个数|数目|总数)\s*(?:再|就|直接|也)?\s*{_VERB}\s*(\d{{1,6}})\s*(?:个|条|只)?'),
    _SHORT_COMMAND,
)
# In Chinese only filler may surround the command, so other settings or a second instruction are not swallowed by it.
_FILLER = re.compile(r'(?:请|麻烦|帮我|帮忙|好的|好|嗯|那就|那|就|先|再|也|直接|把|将|它|这个|那个|这一版|这一轮|这版|当前|现在|目前|此|本|草稿|方案|计划|生成|最终|总共|共|一共|里面|里|中|上|的|吧|吗|呢|啊|了|一下)*')


_NEGATION = re.compile(
    r"\b(?:not|never|no|cancel(?:led|ed|ling|ing)?|don['’]?t|cannot|\w+n['’]t)\b|不要|不用|不必|不准|不想|别|取消|撤销|勿",
    re.I,
)


_NON_POSITIVE = re.compile(r'(?<![A-Za-z0-9_.-])(?<!\d,)(?:-\s*\d+(?:\.\d+)?|0+(?:\.0+)?)(?!\d|\.\d)')
_COUNT_PREFIX = re.compile(
    rf'(?:(?:生成|数量|个数|数目|总数)\s*(?:{_VERB}|为|是)?|'
    r'\b(?:generate|produce|count|quantity|number(?: of molecules)?|(?:target_)?num_molecules)\s*(?:to|of|is|at)?)\s*[:=]?\s*$',
    re.I,
)
_SIGN = re.compile(r'(?<![a-z0-9_.])[±+-]|\b(?:minus|negative|plus)\b|[负負]', re.I)
_CLAUSE = re.compile(r'[,;。!?]|\b(?:but|and)\b', re.I)
_COUNT_SUBJECT = re.compile(r'数量|个数|数目|总数|\b(?:count|quantity|number)\b', re.I)
_DELTA_PREFIX = re.compile(r'(?:\b(?:by|add|subtract|remove|another)|增加|减少|加上|减去|[加减多少])\s*$', re.I)
_DIRECTION = re.compile(
    r'(?P<increase>\b(?:increase|raise|add)\b|增加|加上|加|多生成|多(?=\s*\d))|'
    r'(?P<decrease>\b(?:decrease|reduce|lower|subtract|remove)\b|减少|减去|减|少生成|少(?=\s*\d))', re.I)


# A locative phrase scopes an existing measure; "of" instead changes what is counted.
_SCOPE_WORD = r"(?!(?:if|unless|when|until|only|per|of|by|to|or)\b)[^\W\d_]+"
_COUNT_SCOPE = rf"(?:for|in|on) (?:{_SCOPE_WORD} ){{0,7}}{_SCOPE_WORD}"
_COUNT_NOUN = r'(?:生成|目标|分子)*(?:数量|个数|数目|总数|数)'


def _count_noun(prefix):
    """Check the full Chinese measure, including qualifiers outside the quoted evidence."""
    subject = re.sub(rf'\s*(?:{_VERB}|为|是|[:=])?\s*$', '', prefix).rsplit('的', 1)[-1].strip()
    noun = re.search(rf'{_COUNT_NOUN}(?:上)?(?:再)?$', subject)
    if noun:
        return bool(_FILLER.fullmatch(subject[:noun.start()].strip()))
    return bool(_FILLER.fullmatch(subject))


def _relative_object(subject, unit):
    """Validate the measured noun independently of its position relative to the operand."""
    if re.search(r'[\u3400-\u9fff]', subject):
        return bool(re.fullmatch(_COUNT_NOUN, subject.rsplit('的', 1)[-1].strip()))
    if (_CLAUSE.search(subject) or re.search(r'\b(?:by|or|to)\b', subject)
            or not re.fullmatch(r"[^\W\d_]+(?:[ ’'-]+[^\W\d_]+)*", subject)):
        return False
    # A scope modifies the count. An "of" complement identifies what is counted.
    quantity = _COUNT_SUBJECT.search(subject)
    if not quantity:
        return bool(unit and unit != '个')
    head, tail = subject[:quantity.start()], subject[quantity.end():]
    if not re.fullmatch(r'(?:(?:the|this|that|our|my) )?(?:[a-z]+(?:ly|ed|ing) )*'
                        r'(?:current )?(?:draft |target )?(?:molecule )?', head):
        return False
    return bool(re.fullmatch(rf'(?: of molecules?)?(?: {_COUNT_SCOPE})?', tail))


def _signed_count(text, count_context):
    """A sign on a target is not evidence of an instruction to change by that amount."""
    standalone = count_context and not _CLAUSE.search(text.rstrip('.。!'))
    for match in _SIGN.finditer(text):
        before, after = text[:match.start()].rstrip(), text[match.end():].lstrip()
        clause = _CLAUSE.split(before)[-1]
        if not after or _NEGATION.search(clause):
            continue
        if match.group() in {'负', '負'} and unicodedata.numeric(after[0], None) is None:
            continue
        target = re.search(rf'(?:{_VERB}|\bto|=)$', before, re.I)
        if target and match.group().lower() in {'+', 'plus'}:
            continue
        if (_COUNT_PREFIX.search(clause) or _COUNT_SUBJECT.search(clause)
                or standalone and (not before or target or _DELTA_PREFIX.search(clause))
                or re.match(r'[\w-]+(?:\s+\w+){0,3}\s*(?:个(?:分子)?|molecules?\b)', after, re.I)):
            return True
    return False


def _final_count_matches(clause, amount):
    """Require one independent unsigned integer, not a sign, range or computed total."""
    numbers = list(re.finditer(r'\d+', clause))
    if len(numbers) != 1 or numbers[0].group() != str(amount):
        return False
    number = numbers[0]
    before, after = clause[:number.start()], clause[number.end():]
    return not (_SIGN.search(clause) or _NEGATION.search(clause) or _DELTA_PREFIX.search(before)
                or re.search(r'[a-zA-Z_.]$', before) or re.match(r'[a-zA-Z_%]|\.\d', after))


_RELATIVE_BOUNDARY = re.compile(r'[,;。!?\n]|\.(?!\d)|\b(?:but|and)\b', re.I)
_RELATIVE_NEGATION = re.compile(rf'{_NEGATION.pattern}|不(?!变)|尚未|还没|撤回|禁止|\bwithdraw\b', re.I)


_ONES = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
_TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()
_WORDS = {word: i for i, word in enumerate(_ONES)}
_WORDS.update({word: i * 10 for i, word in enumerate(_TENS, 2)})
_WORD_NUMBER = re.compile(r'\b(' + '|'.join(_WORDS) + r')\b(?:[ -](' + '|'.join(_ONES[1:10]) + r')\b)?', re.I)


def _numeric_text(text):
    def english(match):
        value = _WORDS[match[1].lower()]
        if match[2]:
            if value < 20:
                return match.group()
            value += _WORDS[match[2].lower()]
        return str(value)

    def chinese(match):
        left, tens, right = match.groups()[:3]
        value = unicodedata.numeric(left, 1) if left else 1
        return str(int(value * 10 + (unicodedata.numeric(right) if right else 0) if tens else value))

    text = _WORD_NUMBER.sub(english, text)
    return re.sub(r'([零一二两三四五六七八九]?)(十)([一二三四五六七八九]?)|([零一二两三四五六七八九])(?=\s*个)',
                  lambda m: str(int(unicodedata.numeric(m[4]))) if m[4] else chinese(m), text)


def effective_count(active):
    value = active.requirements.get('num_molecules')
    if value is None and active.workflow:
        value = active.generation.get(count_field(active.generation.get('engine')))
    return value


def _operand_scope(text, evidence, semantic):
    """Evidence locates a clause. It cannot trim off a sign, negation or unit."""
    parts = [part.strip() for part in _RELATIVE_BOUNDARY.split(text) if part.strip()]
    if evidence:
        matches = [part for part in parts if evidence in part]
    else:
        matches = [part for part in parts if re.search(r'\d', part) and _DIRECTION.search(part)]
        if len(matches) > 1:
            matches = [part for part in matches if _COUNT_SUBJECT.search(part) or re.search(r'分子|molecules?', part, re.I)]
    if len(matches) != 1:
        return None
    local = matches[0]
    if _RELATIVE_NEGATION.search(local) or parts.count(local) != 1:
        return None
    for part in parts:
        if part == local:
            continue
        if re.search(r'\b(?:cancel|withdraw)\b|撤回|撤销', part, re.I):
            return None
        if _COUNT_SUBJECT.search(part) or re.search(r'分子数|\bmolecules?\b', part, re.I):
            return None
        # Structured evidence allows another independently scoped instruction.
        # Legacy output needs a distinct choice or measurement in the other clause.
        topic = re.search(r'\b\w+ (?:settings?|choices?|options?)\b|[\u3400-\u9fff]+(?:设置|参数|选择|选项)', part, re.I)
        tokens = set(re.findall('[a-z_]+', part.lower()))
        named = tokens.intersection(type(semantic.changes).model_fields)
        if re.search(r'\d', part) and not (evidence or semantic.changes.model_fields_set - {'num_molecules'}):
            return None
        direction = _DIRECTION.search(part)
        if direction and (direction.end() - direction.start() > 1 or direction.start() == 0) and not (
                topic or named or re.search(r'\d', part)):
            return None
        if not (topic or named or evidence or re.search(r'\b(?:anything else|the rest)\b', part, re.I)) and _RELATIVE_NEGATION.search(part):
            return None
        if not evidence and _RELATIVE_NEGATION.search(part) and not (_COUNT_SUBJECT.search(local) or re.search(r'分子|molecules?', local, re.I)):
            return None
    return local


def separate_instruction(message):
    text = unicodedata.normalize('NFKC', message)
    return sum(bool(part.strip()) for part in _RELATIVE_BOUNDARY.split(text)) > 1


_NUMBER = re.compile(r'\d+(?:\.\d+)?')
_PERCENT = re.compile(r'%|百分之|\bper\s*cent\b', re.I)
_FACTOR = re.compile(r'倍|×|\*|\b(?:times|multiply)\b|\bx\s*(?=\d)|(?<=\d)\s*x\b', re.I)
_ALTERNATIVE = re.compile(r'\bor\b|或', re.I)
_DESTINATION = re.compile(rf'(?:{_VERB}|\bto|=)\s*$', re.I)
# A measurement can share a number with a molecule count. Check its unit,
# never require a particular verb, prefix or sentence around that unit.
_OTHER_MEASURE = re.compile(
    r'\b(?:top|steps?|scores?|atoms?|residues?|fragments?|jobs?|tasks?|hours?)\b|'
    r'步数|步骤|(?:原子|残基|片段|任务|作业|位点|轮次|构象)(?=数量|个数|总数|数目|数\b)', re.I)


@lru_cache(maxsize=None)
def _parameter_label(engine=None, key=None):
    """Use the same field identifiers and display labels for binding and exclusion."""
    from backend.agent.knowledge.help_catalog import load_catalog

    names = {key} if key else {'top_k', 'top-k'}
    if key in (None, 'seed'):
        names.add('种子')
    for entry in load_catalog()['entries']:
        field = entry.get('default_key')
        if not key and entry['group'] in {'properties', 'poses'}:
            field = entry['id']
        if field and (not key or (entry.get('model'), field) == (engine, key)):
            names.update([field, *entry['aliases']])
            names.update(label['title'] for label in entry['translations'].values())
    names.update(name.replace('_', ' ') for name in list(names))
    labels = '|'.join(map(re.escape, sorted(names, key=len, reverse=True)))
    return re.compile(rf'(?<![a-z0-9_.])(?:{labels})(?![a-z0-9_])', re.I)


def _unsigned(before, after, *, factor=False):
    """Check both edges in the source even when the quote ends inside a token."""
    if factor:
        before = re.sub(r'\bx$', '', before, flags=re.I)
        after = re.sub(r'^x\b', '', after, flags=re.I)
    return not (re.search(r'[\d._a-z]$', before, re.I)
                or re.search(r'(?:[±+−–—~⁄/<>-]|\d[.,]|\d\s+|\b(?:negative|minus|plus)\b|[负負])\s*$', before, re.I)
                or re.match(r'[\d_a-z]|[.,]\d|\s*(?:[±+−–—~⁄/<>-]|\d)', after, re.I))


def named_number(message, engine, key, value):
    """Bind a literal to its own label, ignoring unrelated clauses."""
    text = unicodedata.normalize('NFKC', message)
    labels = list(_parameter_label(engine, key).finditer(text))
    if len(labels) != 1:
        return False
    label = labels[0]
    left = _RELATIVE_BOUNDARY.split(text[:label.start()])[-1]
    right = _RELATIVE_BOUNDARY.split(text[label.end():], maxsplit=1)[0]
    # Adjacent assignments need no punctuation between them.
    *previous, left = _parameter_label().split(left)
    right = _parameter_label().split(right, maxsplit=1)[0]
    context = left + ' ' + right
    if (_RELATIVE_NEGATION.search(context) or _ALTERNATIVE.search(context)
            or any(other in context.lower() for other in COUNT_LIMITS if other != engine)):
        return False
    number = _NUMBER.search(right)
    if number:
        start = label.end() + number.start()
        gap, tail = right[:number.start()], right[number.end():]
        following = _NUMBER.search(tail)
        if following and re.match(r'\s*(?:molecules?\b|个分子)', tail[following.end():], re.I):
            tail = tail[:following.start()]
        if (_NUMBER.search(tail) or _COUNT_SUBJECT.search(gap) or _OTHER_MEASURE.search(gap)
                or _DELTA_PREFIX.search(gap)
                or _PERCENT.search(gap) or _FACTOR.search(gap)
                or _DIRECTION.search(left + ' ' + gap) and not _DESTINATION.search(gap)):
            return False
    else:
        numbers = list(_NUMBER.finditer(left))
        if (previous or len(numbers) != 1 or _DIRECTION.search(left)
                or _COUNT_SUBJECT.search(left) or _OTHER_MEASURE.search(left)):
            return False
        number = numbers[0]
        start = label.start() - len(left) + number.start()
        tail = left[number.end():]
    end = start + len(number.group())
    return bool(_unsigned(text[:start], text[end:]) and not _PERCENT.search(tail)
                and not _FACTOR.search(tail) and not re.match(r'\s*(?:步|个|分子|molecules?\b)', tail, re.I)
                and Fraction(number.group()) == Fraction(str(value)))


def _numeric_source(text):
    # Collapse a parenthetical transcription only when both values agree.
    return re.sub(r'(?<![\d.])(\d{1,32})\s*\(\s*\1\s*\)', r'\1', _numeric_text(text))


def _operand_issue(text, evidence, operation, operand, engine):
    """Locate the excerpt before converting number words. Keep both source edges."""
    # Allow spacing around numbers without joining digits or rewriting the source.
    pieces = re.split(r'(\d+(?:\.\d+)?)', evidence)
    if any(part.isspace() for part in pieces):
        return 'conflict'
    pattern = r'[^\S\n]*'.join(r'\s+'.join(map(re.escape, part.split())) for part in pieces if part)
    if _NUMBER.fullmatch(evidence):
        pattern = rf'(?<!\d){pattern}(?!\d)'
    excerpts = list(re.finditer(pattern, text))
    if len(excerpts) != 1:
        return 'conflict' if excerpts else 'insufficient_evidence'
    excerpt = excerpts[0]
    evidence = _numeric_source(excerpt.group())
    prefix = _numeric_source(text[:excerpt.start()])
    text = _numeric_source(text)
    if not text.startswith(prefix + evidence):
        return 'insufficient_evidence'
    numbers = list(_NUMBER.finditer(evidence))
    matches = [n for n in numbers if len(n.group()) <= 65 and Fraction(n.group()) == operand]
    if not matches:
        return 'insufficient_evidence'
    if len(matches) != 1:
        return 'conflict'
    number = matches[0]
    start = len(prefix) + number.start()
    end = start + len(number.group())
    before, after = text[:start], text[end:]
    if (before[-1:].isnumeric() or after[:1].isnumeric()
            or not _unsigned(before, after, factor=operation == 'multiply')):
        return 'conflict'
    if operation in {'absolute', 'increase', 'decrease'} and '.' in number.group():
        return 'conflict'
    if any(before.count(opening) > before.count(closing) and closing in after
           for opening, closing in ('“”', '‘’', '「」', '『』', '«»')) or (
            before.count('"') % 2 and '"' in after):
        return 'conflict'
    left = _RELATIVE_BOUNDARY.split(before)[-1]
    right = _RELATIVE_BOUNDARY.split(after, maxsplit=1)[0]
    # A preceding measurement is outside the operand. A second assignment to
    # this same field, however, cannot be settled by selecting one quote.
    if _RELATIVE_NEGATION.search(left) or _ALTERNATIVE.search(left):
        return 'conflict'
    left = _NUMBER.split(left)[-1]
    outside = before[:len(before) - len(left)] + ';' + after[len(right):]
    directions = set()
    for part in _RELATIVE_BOUNDARY.split(outside):
        if _parameter_label().search(part) or _OTHER_MEASURE.search(part):
            continue
        if _ALTERNATIVE.search(part):
            return 'conflict'
        if _COUNT_SUBJECT.search(part) and not _NUMBER.search(part) and not _RELATIVE_NEGATION.search(part):
            directions.update(match.lastgroup for match in _DIRECTION.finditer(part))
        if _NUMBER.search(part) and not _RELATIVE_NEGATION.search(part) and (
                _COUNT_SUBJECT.search(part) or _NUMBER.fullmatch(part.strip())
                or re.search(r'\d\s*(?:个(?:分子)?|分子|molecules?\b)', part, re.I)
                or any(_COUNT_PREFIX.search(part[:n.start()]) or _DIRECTION.search(part[:n.start()])
                       for n in _NUMBER.finditer(part))):
            return 'conflict'
    following = _NUMBER.search(right)
    if following:
        # A separately named assignment can directly follow the count.
        label = _parameter_label().search(right)
        if label and label.start() < following.start():
            right = right[:label.start()]
    local = left + number.group() + right
    field = re.search(r'(?<![a-z0-9_])(?:target_)?num_molecules(?![a-z0-9_])', local, re.I)
    if field and engine and field.group().lower() != count_field(engine):
        return 'conflict'
    if (_RELATIVE_NEGATION.search(local) or _ALTERNATIVE.search(local)
            or _NUMBER.search(right) or _parameter_label().search(local)
            or _OTHER_MEASURE.search(local)
            or re.match(r'\s*(?:步|个步)', right)):
        return 'conflict'
    if re.match(r'\s*(?:[mkµμnu]?g|[mkµμnu]?mol|[mkµμnu]?M|mL|Da|kDa|kcal|kJ|nm|Å|°C)\b', right):
        return 'conflict'
    percent, factor = bool(_PERCENT.search(local)), bool(_FACTOR.search(local))
    if percent != operation.startswith('percent_') or factor != (operation == 'multiply'):
        return 'conflict'
    directions.update(match.lastgroup for match in _DIRECTION.finditer(local))
    if len(numbers) == 1:
        directions.update(match.lastgroup for match in _DIRECTION.finditer(evidence))
    destination = _DESTINATION.search(left)
    if operation == 'multiply':
        if directions and not destination:
            return 'conflict'
    elif operation in {'absolute', 'percent_of'}:
        if not destination and (_DELTA_PREFIX.search(left) or directions):
            return 'conflict'
    elif destination or directions - {operation.removeprefix('percent_')}:
        return 'conflict'
    return None


def _total(operation, operand, current):
    if operation == 'absolute':
        return operand
    if operation.startswith('percent_'):
        operand *= Fraction(current, 100)
    if operation == 'multiply':
        return current * operand
    if operation == 'percent_of':
        return operand
    return current + operand if operation in {'increase', 'percent_increase'} else current - operand


def _resolved(semantic, total):
    changes = semantic.changes.model_copy(update={'num_molecules': int(total)})
    return semantic.model_copy(update={'changes': changes, 'count_operation': 'absolute',
                                       'count_operand': None, 'count_object': None, 'count_evidence': ''}), False


def resolve_count(message, semantic, active, limit, *, awaiting_count=False, audit=None):
    """Resolve one routed operand against saved state before the planner sees it."""
    amount = semantic.count_value
    operation = semantic.count_operation
    structured = semantic.count_operand is not None or semantic.count_object is not None or bool(semantic.count_evidence)
    complete = semantic.count_operand is not None and semantic.count_object is not None and bool(semantic.count_evidence)

    def reject(reason):
        if structured and audit is not None:
            audit['count_rejection'] = reason
        return semantic, True

    if semantic.count_object == 'other' and amount is None:
        return semantic, False
    if structured and semantic.count_operand is None and (
            semantic.count_object or 'count_operand' in semantic.model_fields_set):
        return reject('missing_operand')
    if (operation == 'ambiguous' or semantic.count_object in {'other', 'ambiguous'}
            or semantic.changes.num_molecules not in (None, amount)):
        return reject('conflict')
    if semantic.count_operand is not None and semantic.count_object and not semantic.count_evidence:
        return reject('insufficient_evidence')
    if not complete and semantic.count_evidence and message.count(semantic.count_evidence) != 1:
        return reject('insufficient_evidence')
    # The comparison refers to the pre-edit value, never to an operand.
    if (semantic.condition == 'current_equals' and semantic.condition_authorized
            and semantic.condition_evidence and message.count(semantic.condition_evidence) == 1):
        message = message.replace(semantic.condition_evidence, ';' if complete else '', 1).strip(' ,，;；')
    text = unicodedata.normalize('NFKC', message).replace('−', '-').strip()
    evidence = unicodedata.normalize('NFKC', semantic.count_evidence).replace('−', '-').strip().rstrip('.,;。!?')
    if complete:
        evidence = evidence.lstrip(',;。!?').strip()
    if semantic.count_evidence and not re.search(r'\d', _numeric_text(evidence)):
        return reject('insufficient_evidence')
    if amount is None and operation == 'absolute' and not structured:
        return semantic, non_positive_count(text) or _signed_count(text, awaiting_count)
    separate_choice = bool(evidence and (semantic.reselect or semantic.unresolved_parameters))
    if amount is None:
        return reject('missing_operand')
    if not re.fullmatch(r'[0-9]{1,32}(?:\.[0-9]{1,32})?', str(amount)):
        return reject('insufficient_evidence')
    if semantic.ambiguities and not semantic.unresolved_parameters and not semantic.requires_planning and not separate_choice:
        return reject('conflict')
    current = effective_count(active)
    ratio = operation == 'multiply' or operation.startswith('percent_')
    if not ratio and type(amount) is not int:
        return reject('insufficient_evidence')
    operand = Fraction(str(amount))
    if operand <= 0:
        return reject('out_of_range')
    engine = semantic.changes.engine or active.generation.get('engine')
    if semantic.count_object == 'target_num_molecules' and engine != 'ecloudgen':
        return reject('conflict')
    if complete:
        if semantic.read_only or semantic.condition and not semantic.condition_authorized:
            return reject('conflict')
        issue = _operand_issue(text, evidence, operation, operand, engine)
        if issue:
            return reject(issue)
        if operation != 'absolute' and (current is None or current <= 0):
            return reject('missing_base')
        total = _total(operation, operand, current)
        if total.denominator != 1 or not 1 <= total <= limit:
            return reject('out_of_range')
        return _resolved(semantic, total)
    if ratio or any(_ALTERNATIVE.search(part) and (not evidence or evidence in part
                    or not re.search(r'\d', part)) for part in _RELATIVE_BOUNDARY.split(text)):
        return semantic, True
    if operation == 'absolute':
        if semantic.changes.num_molecules is None:
            semantic = semantic.model_copy(update={'changes': semantic.changes.model_copy(update={'num_molecules': amount})})
        if amount > limit:
            return semantic, True
        clauses = re.split(r'[;。!?\n]|[.,](?!\d)', text.rstrip('.。!?'))
        final = clauses[-1].strip()
        invalid_target = non_positive_count(text) or _signed_count(text, True)
        if len(clauses) > 1 and (invalid_target or explicit_count(clauses[0]) is not None):
            if evidence in final and _final_count_matches(final, amount):
                # A correction can inherit the object from the earlier request.
                # An unlabelled replacement has no trailing measurement.
                prefix, suffix = final.split(str(amount), 1)
                if _COUNT_PREFIX.search(prefix):
                    text, invalid_target = final, False
                elif (re.fullmatch(r'\s*(?:instead)?', suffix, re.I)
                      and len(prefix.split()) <= 1 and not _DIRECTION.search(prefix)):
                    return semantic, False
        if invalid_target or requested_count(text) not in (None, amount):
            return semantic, True
        if (len(clauses) > 1 and (_SIGN.search(final) or _NON_POSITIVE.search(final))
                and not any(named_number(final, active.generation.get('engine'), key, value)
                            for key, value in semantic.generation.items())):
            return semantic, True
        candidates = []
        for part in _RELATIVE_BOUNDARY.split(text):
            numeric = _numeric_text(part)
            for number in re.finditer(r'\d+', numeric):
                before, after = numeric[:number.start()], numeric[number.end():]
                if _NEGATION.search(before) or _DELTA_PREFIX.search(before):
                    continue
                if structured and _COUNT_SUBJECT.search(before):
                    subject = re.sub(r'^(?:please\s+)?\w+\s+(?=the\b)', '', before.strip().lower())
                    subject = re.sub(r'\s*(?:to|=|is|at)$', '', subject)
                    if subject.isascii() and not _relative_object(subject, ''):
                        continue
                    if not subject.isascii() and not _count_noun(before):
                        continue
                unit = re.match(r'\s*(?:个(?:分子)?|分子|molecules?\b)', after, re.I)
                if unit and unit.group().strip() == '个' and structured:
                    unit = not before.strip() or _COUNT_PREFIX.search(before) or _SHORT_COMMAND.fullmatch(part.strip())
                    if unit and not _COUNT_PREFIX.search(before) and re.match(r'\s*个[\u3400-\u9fff]', after):
                        unit = False
                reference = (current is not None or awaiting_count) and re.search(
                    r'\b(?:it|that|this)\s*(?:to|at|=)?\s*$', before, re.I)
                if not (_COUNT_PREFIX.search(before) or requested_count(part) is not None or unit or reference
                        or not before.strip() and not after.strip()):
                    continue
                if (re.search(r'[\d.,%/-]$|[a-z_]$', before, re.I)
                        or re.match(r'\s*(?:[%倍步/~-]|\.\d)', after)
                        or structured and re.match(r'\s*个(?!分子)[\u3400-\u9fff]', after)
                        or re.match(r'\s*[a-z]', after, re.I) and not re.match(r'\s*(?:molecules?|if)\b', after, re.I)):
                    return semantic, True
                candidates.append((part, number.group()))
        if candidates:
            return semantic, (len(candidates) != 1 or evidence not in candidates[0][0]
                              or candidates[0][1].lstrip('0') != str(amount))
        # Legacy saved turns carry the resolved total, never add it again.
        if not structured and current and _DIRECTION.search(text):
            direction = _DIRECTION.search(text).lastgroup
            delta = abs(amount - current)
            if delta and (amount > current) == (direction == 'increase'):
                replay = semantic.model_copy(update={'count_operation': direction, 'count_operand': delta,
                    'changes': semantic.changes.model_copy(update={'num_molecules': delta})})
                return semantic, resolve_count(message, replay, active, limit)[1]
        # Older intents also describe inherited and inferred settings without a raw operand.
        return semantic, structured or bool(re.search(r'\d', _numeric_text(text)))
    if current is None or current <= 0:
        return semantic, True
    text = _numeric_text(text)
    if evidence:
        evidence = _numeric_text(evidence)
    # Keep the fronted measurement and its predicate in one scope.
    text = re.sub(r'^(\s*by\s+\d+(?:\s+molecules?)?),\s*', r'\1 ', text, flags=re.I)
    # Normalize passive inflections only for operand verification, never for receipts.
    passive = re.compile(r'\b(increase|decrease|raise|reduce|remove)d\b|\b(add|lower|subtract)ed\b', re.I)
    text, evidence = (passive.sub(lambda m: m[1] or m[2], part) for part in (text, evidence))
    text = _operand_scope(text, evidence, semantic)
    if not text or _SIGN.search(text) or re.search(r'%|百分之|\bper\s*cent\b', text, re.I):
        return semantic, True
    numbers = list(re.finditer(r'\d+', text))
    if len(numbers) != 1 or len(numbers[0].group()) > 9:
        return semantic, True
    directions = list(_DIRECTION.finditer(text))
    if len(directions) != 1 or directions[0].lastgroup != operation:
        return semantic, True
    number, direction = numbers[0], directions[0]
    boundary = _RELATIVE_BOUNDARY
    prefix = boundary.split(text[:direction.start()])[-1].strip()
    if number.end() <= direction.start():
        # A fronted measurement needs its own delta marker and an explicit object.
        leading = boundary.split(text[:number.start()])[-1].strip().lower()
        suffix = text[number.end():direction.start()].rstrip().removesuffix(',')
        if leading != 'by' or not text[number.start() - 1].isspace() or boundary.search(suffix):
            return semantic, True
        prefix = boundary.split(text[direction.end():], maxsplit=1)[0].strip()
        if not direction.group().isascii() or not _COUNT_SUBJECT.search(prefix):
            return semantic, True
        relation = ''
    else:
        relation = text[direction.end():number.start()]
        suffix = boundary.split(text[number.end():], maxsplit=1)[0]
    if boundary.search(relation) or re.search(r'[a-z_.]$', relation, re.I):
        return semantic, True
    between = ' '.join(relation.lower().split()).removesuffix(' another')
    ending = re.match(r'(?:\s*(个(?:分子)?|分子|(?<=\s)molecules?\b))?', suffix, re.I)
    unit = (ending[1] or '').lower()
    remainder = suffix[ending.end():]
    if re.match(r'[a-z]', remainder, re.I):
        return semantic, True
    tail = ' '.join(remainder.lower().split())
    subject = between.removesuffix(' by') if between != 'by' else ''
    # Only a direct object linked by "by" may rely on the unit for its meaning.
    object_unit = unit if between.endswith(' by') else ''
    if not direction.group().isascii():
        # Separate a possessive scope from the measured noun. An arbitrary scope
        # must not turn a different measurement (e.g. atom count) into a draft edit.
        scoped = re.fullmatch(rf'在[\u3400-\u9fff]*(?:{_COUNT_SUBJECT.pattern}|基础)上(?:再)?(?:多|少)?', prefix)
        if not scoped and not _count_noun(prefix):
            return semantic, True
    else:
        if subject and not between.endswith(' by'):
            return semantic, True
        before = re.sub(r'^(?:(?:can|could|would) you\b\s*)?(?:please\b\s*)?', '', prefix.lower())
        if before and not re.fullmatch(_COUNT_SCOPE, before):
            before = re.sub(r' (?:is|was|(?:should|must|will)(?: be)?)$', '', before)
            if subject:
                return semantic, True
            subject = before
    if tail and not re.fullmatch(_COUNT_SCOPE, tail):
        if subject:
            return semantic, True
        if direction.group().isascii() and between != 'by':
            marker = 'to ' if operation == 'increase' else 'from '
            if direction.group().lower() not in {'add', 'subtract', 'remove'} or not tail.startswith(marker):
                return semantic, True
            tail = tail.removeprefix(marker)
        subject = tail
    if subject and not _relative_object(subject, object_unit):
        return semantic, True
    operand = int(number.group())
    # Broad verbs still require an explicit object to verify a routed total.
    if amount != operand and not subject and direction.group().lower() in {'raise', 'reduce', 'lower', 'remove'}:
        return semantic, True
    total = current + operand if operation == 'increase' else current - operand
    if (operand <= 0 or structured and amount != operand
            or amount not in {operand, total} or not 1 <= total <= limit):
        return semantic, True
    # Persist the resolved value in the turn audit so a retry cannot apply the delta twice.
    return _resolved(semantic, total)


def non_positive_count(message):
    """Match a requested count without mistaking ranges, identifiers or signed coordinates for one."""
    text = unicodedata.normalize('NFKC', message).replace('−', '-')
    for match in _NON_POSITIVE.finditer(text):
        before = text[:match.start()].rstrip()
        after = text[match.end():].lstrip()
        if (match.group().startswith('-') and before[-1:].isdigit()) or re.match(r'-\s*\d', after):
            continue
        if _NEGATION.search(re.split(r'[,.。;!?]|\b(?:but|and)\b', before, flags=re.I)[-1]):
            continue
        if (_COUNT_PREFIX.search(before) or re.match(r'(?:个\s*)?(?:分子|molecules?\b)', after, re.I)
                or after.startswith('个') and re.search(rf'{_VERB}$', before)):
            return True
    return False


def invalid_count_command(message, *, awaiting_count=False):
    """Reject isolated numeric edits locally. Let the router disambiguate quoted or hypothetical values."""
    text = unicodedata.normalize('NFKC', message).replace('−', '-').strip()
    if awaiting_count and _NON_POSITIVE.fullmatch(text):
        return True
    if not non_positive_count(text):
        return False
    number = _NON_POSITIVE.search(text)
    before, after = text[:number.start()].strip(), text[number.end():].strip()
    if not re.fullmatch(r'(?:个|条|只)?\s*(?:分子|molecules?)?\s*[.!。]*', after, re.I):
        return False
    prefix = _COUNT_PREFIX.search(before)
    if prefix and _FILLER.fullmatch(before[:prefix.start()].strip()):
        return True
    return requested_count(before + ' ' + number.group().lstrip('-') + ' ' + after) is not None


def requested_count(message):
    """N when the whole message is a short command to change the count to N, else None."""
    text = unicodedata.normalize('NFKC', message)
    if _NEGATION.search(text):
        return None
    absolute = _ABSOLUTE.fullmatch(' '.join(text.lower().split()).removeprefix('please ').rstrip('.!'))
    if absolute and not absolute['field']:
        return int(absolute['amount'])
    for pattern in _PATTERNS:
        match = pattern.search(text)
        if match:
            rest = re.sub(r'[\W_]+', '', text[:match.start()] + text[match.end():])
            clean = _FILLER.fullmatch(rest) and not re.search(r'[%倍/±+−~-]', text)
            return int(match.group(1)) if clean and not re.search(r'\d', rest) else None
    return None


def explicit_count(message):
    """A single unambiguous generation count, including initial requests."""
    count = requested_count(message)
    if count is not None:
        return count
    text = unicodedata.normalize('NFKC', message)
    if _NEGATION.search(text):
        return None
    counts = []
    for match in re.finditer(r'(?<![a-zA-Z0-9_.-])(?<!\d,)\d{1,6}(?![a-zA-Z0-9_]|[.,]\d)', text):
        if _DELTA_PREFIX.search(text[:match.start()]):
            continue
        if (_COUNT_PREFIX.search(text[:match.start()])
                or re.match(r'\s*(?:个\s*)?(?:分子|molecules?\b)', text[match.end():], re.I)):
            counts.append(int(match.group()))
    return counts[0] if len(counts) == 1 else None


def count_field(engine):
    return 'target_num_molecules' if engine == 'ecloudgen' else 'num_molecules'


# Unlike requested_count (a recovery hint), a receipt must account for the entire instruction.
_COUNT_OBJECT = r'(?:(?:the|this) )?(?:current )?(?:draft |target |molecule )?(?:count|quantity|number of molecules)'
_PRESERVE = re.compile(
    r'(?:keep|leave) (?:everything else|the rest|all other (?:settings|parameters)) (?:unchanged|the same|as is)'
    r'|(?:everything else|the rest|all other (?:settings|parameters)) (?:stays? |remains? )?unchanged'
    r'|(?:其他|其它|其余)(?:设置|参数|部分)?(?:都|均)?(?:保持)?不变')
_ABSOLUTE = re.compile(
    rf'(?:(?:change|set|update|adjust|make|reduce|increase|lower|raise) {_COUNT_OBJECT} (?:to|=) '
    rf'|(?:{_COUNT_OBJECT}|(?P<field>(?:target_)?num_molecules))\s*=\s*)(?P<amount>\d+)(?: molecules?)?')
_RELATIVE = re.compile(
    rf'(?P<verb>increase|raise|decrease|reduce|lower)(?: {_COUNT_OBJECT}|(?= by \d+ molecules?))'
    r' by (?P<amount>\d+)(?: molecules?)?')
_COUNT_COMMAND = re.compile(
    r'(?:请|帮我)?(?:把|将)?(?:当前|这版)?(?:草稿|方案)?的?(?:生成)?'
    rf'(?:{_COUNT_SUBJECT.pattern}|(?=[^\d]*\d+\s*个?分子))\s*(?:再|就|直接)?'
    rf'(?P<verb>{_VERB}|{_DIRECTION.pattern})\s*(?P<amount>\d+)\s*个?(?:分子)?')


def verified_target(message, current, field):
    """Derive a target from one explicit operand and the signed count. Never used to authorize an edit."""
    text = ' '.join(unicodedata.normalize('NFKC', message).lower().split())
    text = re.sub(r'[.!。]$', '', text).strip().removeprefix('please ')
    clauses = re.split(r'\s*[,;。]\s*(?:and )?| and ', text)
    if len(clauses) == 2:
        if _PRESERVE.fullmatch(clauses[1]):
            text = clauses[0]
        elif _PRESERVE.fullmatch(clauses[0]):
            text = clauses[1]
    absolute = _ABSOLUTE.fullmatch(text)
    if absolute:
        return int(absolute['amount']) if absolute['field'] in (None, field) else None
    short = _SHORT_COMMAND.fullmatch(text)
    if short:
        return int(short[1])
    command = _RELATIVE.fullmatch(text) or _COUNT_COMMAND.fullmatch(text)
    if not command:
        return None
    operand = int(command['amount'])
    direction = _DIRECTION.fullmatch(command['verb'])
    if not direction:
        return operand
    return current + operand if direction.lastgroup == 'increase' else current - operand


def pending_edit(message, state):
    """The edit to guarantee for this message, or None: no short command, no draft open for editing, a count out of range, or no change."""
    count = requested_count(message)
    if count is None:
        return None
    from backend.agent.plan_state import active_state
    active = active_state(state or {})
    plan = active.plan
    definition = plan.get('definition') or {}
    run = ((state or {}).get('scientific_state') or {}).get('workflow') or {}
    # The stage draft is what the approval card shows, so it comes first; a saved workflow draft is edited with modify.
    if plan.get('state') == 'awaiting_approval' and active.workflow:
        kind, generation = 'task_plan', active.generation
    elif not plan and run.get('status') == 'awaiting_approval' and active.workflow:
        kind, generation = 'workflow', active.generation
    else:
        return None
    engine = generation.get('engine')
    field = count_field(engine)
    if engine not in COUNT_LIMITS or not 1 <= count <= COUNT_LIMITS[engine] or generation.get(field) == count:
        return None
    return {'kind': kind, 'engine': engine, 'field': field, 'count': count, 'definition': definition, 'plan': run.get('plan')}


def applies(output, edit):
    """True when the decision already carries the change in the shape that is saved for this kind of draft."""
    if edit['kind'] == 'workflow':
        return output.operation == 'modify' and output.quantity_patch == edit['count']
    workflow = output.task_plan.workflow if output.operation == 'task_plan' and output.task_plan else None
    return workflow is not None and getattr(workflow.generation, edit['field'], None) == edit['count']


def hint(edit):
    if edit['kind'] == 'workflow':
        return (f"The user's message changes the saved draft's count to {edit['count']}, but this decision does not apply it. "
                f"Return operation=modify with quantity_patch={edit['count']} and an exact substring of the message in command_evidence. "
                "Do not say the change was made unless the decision applies it.")
    return (f"The user's message changes the stage draft's count to {edit['count']}, but this decision does not apply it. "
            "There is no saved workflow, so return that stage's operation (prepare for a preparation-stage draft, plan for a generation-stage draft) "
            f"with generation_request carrying engine {edit['engine']} and {edit['field']}={edit['count']}, and an exact substring of the message in command_evidence. "
            "Do not say the change was made unless the decision applies it.")


def apply(output, edit, message, language):
    """Write the count into the decision. False (decision untouched) when the changed plan would not validate."""
    from backend.agent.schemas import WorkflowPlan
    from backend.agent.task_plan import TaskPlan
    try:
        if edit['kind'] == 'workflow':
            plan = deepcopy(edit['plan'])
            plan['generation'][edit['field']] = edit['count']
            WorkflowPlan.model_validate(plan)
            changes = {'operation': 'modify', 'quantity_patch': edit['count'], 'task_plan': None}
        else:
            draft = output.task_plan.model_dump(mode='json') if output.task_plan and output.task_plan.workflow else deepcopy(edit['definition'])
            draft['workflow']['generation'][edit['field']] = edit['count']
            changes = {'operation': 'task_plan', 'task_plan': TaskPlan.model_validate(draft), 'quantity_patch': None}
    except ValueError:
        return False
    changes.update(generation_request=None, preparation_request=None, missing_requirements=[], clarification_fields=[],
                   command_evidence=message.strip(),
                   message=(f"数量已改为 {edit['count']}，新草稿可在右侧卡片核对，计算尚未开始。" if language == 'zh'
                            else f"The count is now {edit['count']}. The revised draft is on the right. Computation has not started."))
    for key, value in changes.items():
        setattr(output, key, value)
    return True
