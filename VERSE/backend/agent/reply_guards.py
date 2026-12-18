"""Format final answers and cite the actual failure evidence read by this turn."""
import logging
import re

from backend.agent.errors import log_failure

_UI_TERMS = {
    'quantity_patch': ('分子数量', 'molecule count'),
    'target_num_molecules': ('目标分子数量', 'target molecule count'),
    'num_molecules': ('分子数量', 'molecule count'),
    'prefilter_request': ('前筛条件', 'prefilters'),
    'task_plan': ('阶段方案', 'stage plan'),
    'generation_request': ('生成设置', 'generation settings'),
    'postprocessing_choice': ('后处理选择', 'evaluation choice'),
    'future_selection': ('结果筛选条件', 'result selection criteria'),
    'top_k': ('保留数量', 'number to keep'),
    'postprocessing_enabled': ('后处理开关', 'evaluation setting'),
    'sort_by': ('排序指标', 'ranking metric'),
    'plan_version': ('方案版本', 'plan version'),
    'site_request': ('位点设置', 'binding site settings'),
    'normalized_plan': ('方案', 'plan'),
    'patch operation': ('修改', 'change'),
    'patch operations': ('修改', 'changes'),
    'patch_ops': ('修改', 'changes'),
    'patch': ('修改', 'change'),
}
_INTERNAL_FIELD = re.compile(r'(?<![a-z0-9_])`?(' + '|'.join(_UI_TERMS) + r')`?(?![a-z0-9_])', re.I)


def user_facing_terms(message, language):
    index = 0 if language == 'zh' else 1
    message = re.sub(r'\bsurface patch\b', ('表面区域', 'surface region')[index], message, flags=re.I)
    message = _INTERNAL_FIELD.sub(lambda match: _UI_TERMS[match[1].lower()][index], message)
    return re.sub(r'(?:内部|模型|系统|校验|验证)(?:自动)?重试|(?:internal|model|validation) retr(?:y|ies)|ModelRetry',
                  ('检查', 'review')[index], message, flags=re.I)


def unverified_receipt(message):
    """Action claims in a consultation need a server-owned answer, even after review."""
    return bool(re.search(
        r'(?:已(?:经)?|为你|帮你|我把|我将)[^，。！？\n]{0,48}(?:记下|保存|存下|另存|暂存|批准|提交|执行|启用|关闭|改为|设为|记录|生效)(?!的|后)|'
        r'(?:备选|替代)(?:版本|方案)?.{0,18}(?:并存|仍在|已存在)|'
        r"\b(?:I|we)(?: have|['’]ve)?\s+(?:(?:already|just|successfully)\s+)?"
        r"(?:saved|staged|recorded|approved|submitted|launched|enabled|disabled|changed|updated|created)\b|"
        r"\b(?:draft|alternative|settings|plan|changes?|job|version|request)\s+"
        r"(?:(?:is|are|was|were|has been|have been|now|successfully)\s+)*(?:saved|staged|recorded|approved|submitted|launched)\b",
        message, re.I))


def _reports_action(text):
    # Even a true receipt belongs to the program, never to the scientific explanation.
    reported = (r"(?:^|[.!?]\s+|\b(?:I|we)(?: have|['’]ve)?\s+|"
                r"\b(?:was|were|(?:has|have) (?:already )?been|is now|is|are|remains?)\s+)"
                r"(?:already |just |successfully )?")
    return re.search(
        r'已(?!知)[^，,。！？；;\n]{0,40}?(?:提交|批准|启动|执行|运行|开始|暂停|完成|保存|暂存|记录|生效|'
        r'应用|新建|创建|生成|更新|修改|调整|更改|改为|沿用|保留|复用|设为|设置|启用|禁用|关闭)(?!的|后)|'
        r'(?:提交|启动|执行|创建|新建|修改|保存|更新)了|'
        r'(?:任务|作业)(?:正在运行|执行中)|(?:仍然?|保持)?(?:未变|不变|未改动|未修改|没有变化)|'
        r'(?:请|点击).{0,16}(?:批准|核对.{0,8}卡)|\b(?:review|approve)\b.{0,32}\bcard\b|'
        r'(?:版本|\bversion|\bv)\s*\d+|(?:待|等待)审批|\bawaiting approval\b|'
        r'\b(?:draft|plan|proposal) is new\b|\b(?:job|task) is running\b|'
        r'\b(?:retained|reused) (?:the )?(?:original |current |existing )?(?:draft|plan|proposal)\b|'
        + reported + r'(?:resubmitted|submitted|approved|launched|executed|started|ran|paused|completed|saved|queued|set|'
        r'applied|recorded|created|updated|modified|changed|adjusted|revised|recreated|unchanged|retained|reused|not changed|in effect)\b',
        text, re.I)


def _dismisses_input(text):
    # A pending turn cannot waive an outstanding requirement or invite immediate execution.
    return re.search(
        r'(?:无需|不必|不用|不再?需要).{0,16}(?:补充|提供|输入|填写|确认|选择|上传|信息|操作)|'
        r'(?:信息|输入|资料|条件)(?:已|都|均|全部|已经)*(?:齐全|完整|满足|就绪)|'
        r'(?:直接|立即|现在可以)(?:提交|批准|执行|运行)|'
        r'\b(?:no|nothing)\b[^.!?]{0,48}\b(?:input|information|details|needed|required|necessary)\b|'
        r"\b(?:don['’]t|do not|not)\s+(?:need|needed|required|necessary)\b|"
        r'\b(?:ready to|go ahead and|can now)\s+(?:submit|approve|execute|run|proceed)\b', text, re.I)


def _directs_input(text):
    return re.search(r'(?:请|需要|可以|先|在.{0,8}卡).{0,16}(?:选择|补全|填写|补充|提供|输入|确认|上传|选定|说明)|'
                     r'(?:^|[。！？\n])(?:选择|补全|填写|补充|上传|选定)|'
                     r'\b(?:choose|select|upload|provide|specify|enter|complete|fill in|confirm)\b', text, re.I)


def _sentences(text):
    # Keep the original spacing of the reviewed prose, independent of the interface language.
    return [part for part in re.split(r'(?<=[。！？!?；;\n])|(?<=\.)(?=\s)', text) if part.strip()]


def commit_feedback(template, commit, explanation, language):
    """Select reviewed sentences. A post-commit model cannot introduce new prose or change the receipt."""
    from backend.agent.facts import assertion_issues
    from backend.agent.language import ENGINE_NAMES, commit_text, filter_receipt

    fact, action = commit_text(commit, language)
    separator = '' if language == 'zh' else ' '
    pending = commit['outcome'] == 'needs_input'
    detail = filter_receipt(commit, language) if pending and not commit.get('card_changed') else ''
    body = '\n\n'.join(filter(None, (detail, action)))
    fallback = {'message': separator.join(filter(None, (fact, body)))}
    if pending:
        fallback['reply_body'] = body
    if not explanation.strip() or commit['outcome'] in {'blocked', 'error'}:
        return fallback
    reviewed = _sentences(user_facing_terms(explanation, language))
    if pending or template is None:
        selected = reviewed
    elif template.count('[outcome]') == 1:
        selected = _sentences(user_facing_terms(template.replace('[outcome]', ''), language))
        # Accept only a contiguous excerpt, preserving qualifiers and the language of the review.
        excerpt = ''.join(selected).strip()
        if not excerpt or len(selected) > 4 or not any(
                ''.join(reviewed[i:i + len(selected)]).strip() == excerpt for i in range(len(reviewed))):
            return fallback
    else:
        return fallback
    card = commit['card_summary']
    asking = pending or (commit['outcome'] == 'noop' and not action)
    guidance, science = [], []
    for part in selected:
        sentence = part.strip()
        if '[outcome]' in sentence or re.search(r'[{}|]|\x60{3}|\b\w+_\w+\b', sentence):
            continue
        if unverified_receipt(sentence) or _reports_action(sentence) or (asking and _dismisses_input(sentence)):
            # A request for input may share a line with a false receipt. Recheck the
            # standalone question, never splice clauses into the reviewed explanation.
            if not asking:
                continue
            tail = re.split(r'[，,：:]', sentence, maxsplit=1)[-1].strip()
            if (tail == sentence or not (_directs_input(tail) or tail.endswith(('?', '？')))
                    or _reports_action(tail) or _dismisses_input(tail)):
                continue
            part = sentence = tail
        counts = re.findall(r'(\d+)\s*(?:个\s*(?:候选)?分子|molecules?\b)', sentence, re.I)
        if (card.get('count') is not None and any(count.lstrip('0') != str(card['count']) for count in counts)
                or assertion_issues(sentence, {'tarpass_enabled': card.get('postprocessing')}, {})):
            continue
        if asking and (_directs_input(sentence) or sentence.endswith(('?', '？'))):
            guidance.append(part)
        else:
            science.append(part)
    extra = ''.join(science).strip()
    if any(name.lower() in extra.lower() and name.lower() not in explanation.lower()
           and key != card.get('engine') for key, name in ENGINE_NAMES.items()):
        return fallback
    numbers = r'(?<![A-Za-z])\d+(?:\.\d+)?'
    if set(re.findall(numbers, extra)) - set(re.findall(numbers, explanation)):
        extra = ''
    if guidance:
        action = ''.join(guidance).strip()
    message = '\n\n'.join(filter(None, (fact, detail, extra, action))) if extra or guidance else fallback['message']
    result = {'message': message}
    if extra:
        result['explanation'] = extra
    if pending:
        # Keep the complete message for legacy clients. The UI renders the receipt separately.
        result['reply_body'] = '\n\n'.join(filter(None, (detail, extra, action)))
    return result


def compose_commit_reply(template, commit, explanation, language):
    return commit_feedback(template, commit, explanation, language)['message']


def _flat(text):
    return ' '.join(str(text).split())


def cite_task(message, facts, language):
    """Prefix the message with the task that was read and its last error line, whichever the reply does not already carry."""
    jobs = {}
    for fact in facts:
        result = fact.get('result')
        if fact.get('tool') == 'get_job_diagnostics' and isinstance(result, dict) and result.get('job_id') and not result.get('error_code'):
            jobs[result['job_id']] = result
    failed = [(job, task) for job in jobs.values() for task in job.get('tasks') or []
              if task.get('status') == 'failed' and task.get('error_last_line')]
    if len(failed) > 1:
        # Several failed tasks were read: the reply is about the one whose last line it already quotes, if exactly one.
        failed = [(job, task) for job, task in failed if _flat(task['error_last_line']) in _flat(message)]
    if len(failed) != 1:
        return message  # which task a reply is about is not for code to guess
    job, task = failed[0]
    head, name, short = message[:300].lower(), (job.get('name') or '').strip(), job['job_id'][:8]
    zh = language == 'zh'
    lead = []
    if short.lower() not in head and not (len(name) >= 3 and name.lower() in head):
        label = (f'{name}（编号 {short}）' if zh else f'{name} (id {short})') if name else (f'编号 {short}' if zh else f'id {short}')
        lead.append(f'读取的任务：{label}。' if zh else f'Task read: {label}.')
    line = task['error_last_line']
    if _flat(line) not in _flat(message):
        lead.append(f'日志最后一行（原文）：{line}' if zh else f'Last line of its log, verbatim: {line}')
    return ('' if zh else ' ').join(lead) + '\n\n' + message if lead else message


def final_guards(message, deps):
    language = (deps.safety_assessment or {}).get('language') or deps.interface_language
    guards = (lambda text: user_facing_terms(text, language),
              lambda text: cite_task(text, deps.response_facts, language))
    for guard in guards:
        try:
            message = guard(message)
        except Exception as exc:  # a guard only adds text: it never fails the turn
            log_failure(logging.getLogger('backend-agent'), exc, stage='reply_guard')
    return message
