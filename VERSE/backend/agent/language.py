"""Conversation language and fixed interface text are independent."""
import re


def conversation_message(message, audit):
    """Exclude generated labels and control submissions only from language selection."""
    if audit.get('trigger') or audit.get('clarification') or audit.get('source') in {'card', 'visual_editor'}:
        return ''
    return message or ''


def _prose(message):
    text = re.sub(r'`[^`]*`|https?://\S+|\S+\.[a-zA-Z0-9]{1,8}(?=\s|$)', ' ', message)

    def word(match):
        token = match[0]
        if not token.isalpha() or token.lower() in ENGINE_NAMES:
            return ' '
        return token if token.islower() or token.istitle() else ' '

    # Keep adjacent non-Latin text, even without spaces around an identifier.
    return re.sub(r'[a-zA-Z0-9_]+', word, text)


def has_language_content(message):
    return any(ch.isalpha() for ch in _prose(message))


def prose_language(message):
    """Only strong script or grammatical evidence can override the turn assessment."""
    text = _prose(message)
    if re.search(r'[\u3041-\u3096\u30a1-\u30fa]', text):
        return 'ja'
    han = re.findall(r'[\u3400-\u9fff]', text)
    if any(ch.isalpha() for ch in re.sub(r'[A-Za-z\u3400-\u9fff]', '', text)):
        return None
    words = re.findall(r'[a-z]+', text.lower())
    if han:
        # Han-only titles and names can also be Japanese.
        if len(han) >= 4 and len(han) > len(words) and re.search(r'[。！？]|[的了是在吗呢么这哪请]', text):
            return 'zh'
        return None
    # Latin script alone provides no evidence of English. Look for grammatical
    # structure, independently of the scientific vocabulary.
    if len(words) >= 2 and re.search(r'\b(?:what|which|why|how|where|when)\b', text, re.I):
        return 'en'
    if len(words) >= 3 and re.search(r'\b(?:the|this|these|and|you|please|can I|is it)\b', text, re.I):
        return 'en'
    return None


def reply_language_instruction(language):
    if not language or language == 'und':
        return ''
    return (f"Write all explanatory prose for this turn in the language with ISO 639 code '{language}'. "
            "This takes precedence over the language of earlier turns, examples, tools and UI receipts. "
            "Keep identifiers, structured values and verbatim quotes unchanged.")


def language_mismatch(language, text):
    """For other target languages, retry only substantial, clearly Chinese or English prose."""
    if not language or language == 'und':
        return False
    text = re.sub(r'(?m)^\s*>.*$|"[^"\n]*"|“[^”]*”|「[^」]*」|\[[^\]\n]*\]\([^)]*\)', ' ', text)
    detected = prose_language(text)
    if detected not in {'zh', 'en'} or detected == language:
        return False
    if language in {'zh', 'en'}:
        return True
    prose = _prose(text)
    if detected == 'zh':
        han = re.findall(r'[\u3400-\u9fff]', prose)
        return len(han) >= 12 and len(han) > len(re.findall(r'[a-zA-Z]', prose))
    words = re.findall(r'[a-z]+', prose.lower())
    # A single English label or a loanword in another Latin language is insufficient.
    markers = set(words).intersection({'the', 'this', 'these', 'and', 'you', 'your', 'is', 'are', 'can', 'of', 'to'})
    return len(words) >= 9 and len(markers) >= 3


def interface_text(language, zh, en):
    return zh if language == 'zh' else en


def turn_text(turn, zh, en):
    request = turn.request or {}
    audit = turn.audit or {}
    language = request.get('interface_language')
    if conversation_message(request.get('message'), audit):
        language = audit.get('reply_language') or (audit.get('safety') or {}).get('language') or language
    return interface_text(language, zh, en)


def session_interface_language(db, session):
    """Use the latest explicit request's page language for background notices."""
    from sqlalchemy import or_, select
    from backend.models import AgentTurn
    language = AgentTurn.request['interface_language'].as_string()
    return db.scalar(select(language).where(AgentTurn.session_id == session.id,
        or_(AgentTurn.audit['trigger'].as_string().is_(None), AgentTurn.audit['recovery_of'].as_string().is_not(None)),
        language.in_(('zh', 'en')))
        .order_by(AgentTurn.created_at.desc(), AgentTurn.id.desc()).limit(1)) or 'en'


def session_text(db, session, zh, en):
    return interface_text(session_interface_language(db, session), zh, en)


def task_language(task, fallback='en'):
    return ((getattr(task, 'assessment', None) or {}).get('language')
            or (task.workflow_preferences or {}).get('reply_language') or fallback)


def task_text(task, zh, en):
    return zh if task_language(task) == 'zh' else en


def completion_text(stage, language):
    messages = {
        'preparation': ('交付准备后的蛋白，再确认位点并形成后续阶段草稿。',
                        'Deliver the prepared protein, then review the binding site and draft the next stage.'),
        'generation': ('交付当前阶段的分子生成／优化结果。',
                       'Deliver the molecule generation / optimization results for this stage.'),
        'postprocessing': ('交付当前阶段的评价结果。', 'Deliver the evaluation results for this stage.'),
    }
    return messages[stage][0 if language == 'zh' else 1]


ENGINE_NAMES = {'surfgen': 'SurfGen', 'ecloudgen': 'ECloudGen', 'delete': 'DELETE', 'epso': 'EPSO'}


def read_only_text(commit, language):
    card = commit["card_summary"]
    name = ENGINE_NAMES.get(card.get("engine"))
    pending = commit["pending_settings"]
    text = interface_text(language, "本轮没有写入修改。", "No changes were saved this turn.")
    if card.get("stage") == "generation" and name and commit.get("version"):
        version = commit["version"]
        text += interface_text(language, f"当前方案为 {name} v{version}。", f" The current plan is {name} v{version}.")
    if pending:
        held = ENGINE_NAMES.get(pending.get("engine"), "")
        text += interface_text(language, f"仍有此前的暂存修改。{held}", f" Earlier staged settings remain. {held}").rstrip()
    else:
        text += interface_text(language, "没有暂存的备选方案。", "There is no staged alternative.")
    return text


def filter_receipt(commit, language):
    pending, card = commit["pending_settings"], commit["card_summary"]
    if "prefilters" not in pending and "postprocessing" not in pending:
        return ""
    enabled = pending.get("postprocessing", card.get("postprocessing"))
    parts = []
    if enabled is False:
        parts.append(interface_text(language, "TarPass 未启用，预筛条件不会生效。",
                                    "TarPass is disabled. Prefilters will not run."))
    elif enabled is True:
        parts.append(interface_text(language, "暂存设置中 TarPass 已启用，仍需审批。",
                                    "TarPass is enabled in the staged settings. Approval is still required."))
    else:
        parts.append(interface_text(language, "尚未决定是否启用 TarPass。", "TarPass is still undecided."))
    if "prefilters" in pending:
        rules = pending["prefilters"]
        operators = {"lte": "≤", "gte": "≥", "lt": "<", "gt": ">", "eq": "="}
        summary = ", ".join(f"{'MW' if r['metric'] == 'molecular_weight' else r['metric']} "
                            f"{operators[r['op']]} {r['value']:g}" for r in rules)
        parts.append(summary or interface_text(language, "无预筛条件。", "No prefilters."))
    return " ".join(parts)


def commit_text(commit, language):
    """The model may explain the science, but only these facts describe the action."""
    zh = language == 'zh'
    outcome, card = commit['outcome'], commit['card_summary']
    stage, operation = card['stage'], commit['operation']
    name = ENGINE_NAMES.get(card.get('engine'), '')
    count = card.get('count')
    card_changed = commit.get('card_changed', outcome in {'created', 'updated'} and commit['awaiting_approval'])
    review_card = commit['awaiting_approval'] and (card_changed or outcome in {'reused', 'noop'})
    next_step = ''
    if outcome == 'needs_input':
        if card_changed:
            text = interface_text(language, '已保存阶段草稿，仍需补充信息。',
                                  'The stage draft was saved. More information is needed.')
        elif commit['pending_settings'] or 'site_request' in commit['changed_fields']:
            text = interface_text(language, '选择已暂存，尚未应用到方案。',
                                  'Your choices are saved separately and have not been applied to a draft.')
        elif commit.get('inputs_changed') or 'work_preferences' in commit['changed_fields']:
            text = interface_text(language, '仍需补充信息。', 'More information is needed.')
        else:
            text = interface_text(language, '本次修改尚未生效。', 'The requested change has not been applied.')
        if not card_changed and card.get('state') == 'awaiting_approval':
            text += interface_text(language, '当前方案未改动。', ' The current draft is unchanged.')
        if 'protein_dataset_id' in commit['missing_requirements']:
            next_step = interface_text(language, '请在输入卡中上传或选择蛋白结构文件。',
                                       'Upload or select a protein structure file in the input card.')
        else:
            next_step = interface_text(language, '请补全输入卡中的选项。', 'Complete the remaining fields in the input card.')
    elif outcome == 'blocked':
        text = interface_text(language, '当前无法应用这项操作。', 'This action is unavailable.')
    elif outcome == 'error':
        text = interface_text(language, '本次操作未完成。请检查输入和错误详情。',
                              'This action did not complete. Check the inputs and error details.')
    elif outcome in {'reused', 'noop'}:
        if stage == 'selection':
            text = interface_text(language, '筛选结果和顺序未变。', 'The selection and order are unchanged.')
        elif review_card:
            text = interface_text(language, '已保留当前方案，设置未变。', 'The current draft is unchanged.')
        else:
            text = interface_text(language, '本次未应用修改。', 'No change was applied.')
    elif review_card:
        label = {'preparation': ('蛋白准备', 'preparation'), 'generation': ('分子设计', 'molecular design'),
                 'postprocessing': ('评价', 'evaluation'), 'selection': ('筛选', 'selection')}
        kind = interface_text(language, *label.get(stage, ('当前阶段', 'current stage')))
        if name and stage == 'generation':
            kind = name
        verb = interface_text(language, '新建', 'created') if outcome == 'created' else interface_text(language, '更新', 'updated')
        text = f'已{verb}{kind}方案' if zh else f'The {kind} draft was {verb}'
        fields = {path.split('.')[-1] for path in commit['changed_fields']}
        if stage == 'generation' and count is not None and (outcome == 'created' or fields & {
                'generation', 'workflow', 'count', 'num_molecules', 'target_num_molecules'}):
            text += f'，目标数量为 {count} 个分子' if zh else f' with a target of {count} molecules'
        if outcome == 'updated':
            if any(path.endswith('postprocessing.enabled') for path in commit['changed_fields']):
                text += (interface_text(language, '，后续启用 TarPass', ' and TarPass enabled') if card.get('postprocessing')
                         else interface_text(language, '，后续跳过 TarPass', ' and TarPass disabled'))
            elif 'prefilters' in fields:
                text += interface_text(language, '，前筛条件已调整', ' with revised prefilters')
            elif fields & {'top_k', 'sort_by', 'descending', 'selection'}:
                text += interface_text(language, '，结果筛选条件已调整', ' with revised result selection criteria')
        text += '。' if zh else '.'
    elif operation in {'bind', 'select_context'}:
        text = interface_text(language, '已更新输入选择。', 'The input selection has been updated.')
    elif operation == 'save_site':
        text = interface_text(language, '已保存位点。', 'The binding site has been saved.')
    elif 'work_preferences' in commit['changed_fields']:
        text = interface_text(language, '已保存工作偏好。', 'Your work preferences have been saved.')
    else:
        text = interface_text(language, '已记录本次设置。', 'The requested settings have been recorded.')
    if outcome in {'needs_input', 'error'}:
        if commit.get('inputs_changed'):
            text = interface_text(language, '输入已更新。', 'The inputs were updated. ') + text
        if 'work_preferences' in commit['changed_fields']:
            text = interface_text(language, '已保存工作偏好。', 'Your work preferences were saved. ') + text
    if card.get('state') == 'paused' and outcome not in {'blocked', 'error'}:
        text += interface_text(language, '当前任务已暂停。', ' The current task is paused.')
    if commit['previous_input_rejected'] and outcome in {'reused', 'noop'}:
        text = interface_text(language, '上次的无效输入未应用，', 'The previous invalid input was not applied. ') + text
    if review_card and outcome != 'needs_input':
        next_step = (interface_text(language, '可在右侧筛选卡核对候选集。',
                                    'You can review the candidates on the selection card on the right.')
                     if stage == 'selection' else interface_text(language, '可在右侧卡片核对设置。',
                                                                 'You can review the settings on the card on the right.'))
    return text, next_step


def _metric_label(key, language):
    from backend.agent.facts import metric_title
    if key == 'molecule_id':
        return interface_text(language, '分子编号', 'molecule ID')
    title = metric_title(key, language).split(' · ')[0]
    if key.startswith('original.'):
        return interface_text(language, '原始姿态的', 'original pose ') + title
    if key.startswith('docked.'):
        return interface_text(language, '对接姿态的', 'docked pose ') + title
    return title


def _rules_text(rules, language):
    from tarpass.filters import METRIC_INFO
    operators = {'gt': '>', 'gte': '≥', 'lt': '<', 'lte': '≤', 'eq': '='}
    parts = []
    for rule in rules:
        metric, value = rule['metric'], rule['value']
        label = _metric_label(metric, language)
        if METRIC_INFO[metric]['type'] == 'boolean':
            value = interface_text(language, '是', 'yes') if value else interface_text(language, '否', 'no')
        elif isinstance(value, float) and value.is_integer():
            value = int(value)
        parts.append(f"{label} {operators[rule['op']]} {value}")
    return interface_text(language, '、', ', ').join(parts)


def selection_summary(selection, language):
    parts = []
    if selection.get('filters'):
        parts.append(_rules_text(selection['filters'], language))
    if selection.get('sort_by'):
        label = _metric_label(selection['sort_by'], language)
        descending = selection.get('descending')
        parts.append(interface_text(language, f"按{label}{'降序' if descending else '升序'}排列",
                                    f"sort by {label} {'descending' if descending else 'ascending'}"))
    if selection.get('top_k'):
        count = selection['top_k']
        parts.append(interface_text(language, f'保留前 {count} 个', f'keep the top {count}'))
    return interface_text(language, '，', ', ').join(parts)


def stage_goal(stage, workflow, language, selection=None, *, brief=False):
    """Describe the normalized stage settings independently of the conversation title."""
    from backend.agent.count_edit import count_field
    zh = language == 'zh'
    parts = []
    if stage == 'preparation':
        parts.append('准备蛋白结构' if zh else 'Prepare the protein structure')
    if workflow:
        engine = workflow['generator']
        name = ENGINE_NAMES[engine]
        count = workflow['generation'][count_field(engine)]
        molecules = 'molecule' if count == 1 else 'molecules'
        if stage == 'postprocessing':
            parts.append(f'TarPass 评价 {name} 结果（生成目标 {count} 个分子）' if zh
                         else f'Evaluate {name} results with TarPass (generation target {count} {molecules})')
        else:
            optimize = engine in {'epso', 'delete'}
            parts.append(f"{name} {'优化' if optimize else '生成'} {count} 个分子" if zh
                         else f"{'Optimize' if optimize else 'Generate'} {count} {molecules} with {name}")
        post = workflow['postprocessing']
        if post['enabled']:
            if brief and stage != 'postprocessing':
                parts.append('TarPass')
            elif stage != 'postprocessing':
                parts.append('后续 TarPass 需另行批准' if zh else 'TarPass requires separate approval')
            rules = post['prefilters']
            if rules:
                filters = _rules_text(rules, language) if len(rules) <= (1 if brief else 4) else interface_text(
                    language, f'{len(rules)} 条条件', f'{len(rules)} conditions')
                parts.append(('前筛 ' if zh else 'prefilters ') + filters)
            elif not brief:
                parts.append('不前筛' if zh else 'no prefilters')
            if not brief:
                ranking = selection_summary(selection or workflow.get('selection') or {}, language)
                if ranking:
                    parts.append(('结果筛选 ' if zh else 'result selection ') + ranking)
        else:
            parts.append('跳过 TarPass' if zh else 'skip TarPass')
    return ' · '.join(parts)
