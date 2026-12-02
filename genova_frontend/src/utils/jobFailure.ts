// What a failed job tells the user. The server only returns the raw error text, so the cause is read from keywords in it.
// ponytail: keyword rules cover the failures seen so far; anything else is 'unknown'. Replace with a failure type from
// the backend once it sends one.
export type FailureKind = 'platform' | 'input' | 'unknown'
export interface JobFailure { kind: FailureKind; reason: [zh: string, en: string]; note: [zh: string, en: string] }

const PLATFORM: JobFailure['note'] = ['这是平台一侧的问题，不是你的参数有误。', 'This is a problem on the platform side, not with your parameters.']
const INPUT: JobFailure['note'] = ['需要检查输入或参数后重新提交。', 'Check the input or parameters, then submit again.']
// The error text carries the tail of the model's log and the Python traceback, whose source lines contain words like
// `timeout=7200` or `Chem.SanitizeMol(`: a rule must match what a failure says, never a word that code or a log line uses anyway.
const RULES: Array<[RegExp, JobFailure]> = [
  [/out of memory/i, { kind: 'input', reason: ['计算服务器的显存不够，这次任务没有跑完。', 'The compute server ran out of GPU memory before the job finished.'], note: ['可以减少生成数量后重新提交。', 'Try again with fewer molecules.'] }],
  [/GPU unavailable|CUDA is not accessible|cuda\.is_available|no CUDA GPUs/i, { kind: 'platform', reason: ['计算服务器的显卡暂时不可用，模型没有运行起来。', 'The GPU on the compute server is unavailable, so the model did not start.'], note: PLATFORM }],
  [/\btimed out\b|Timeout(Expired|Error)\b/i, { kind: 'platform', reason: ['任务运行超时，被平台中止。', 'The job ran past its time limit and was stopped.'], note: PLATFORM }],
  [/(could not|cannot|failed to) (read|parse|load) .*\.(pdb|cif|sdf|mol2?)|invalid (pdb|sdf|smiles|molecule)/i, { kind: 'input', reason: ['输入的结构或分子文件无法解析。', 'The input structure or molecule file could not be parsed.'], note: INPUT }],
]
const UNKNOWN: JobFailure = { kind: 'unknown', reason: ['模型运行出现无法识别的错误。', 'The model stopped with an error that could not be identified.'], note: ['尝试以上选项均无法解决后，可联系管理员处理。', 'If none of the options above help, contact the administrator.'] }

export function describeFailure(errorText: string): JobFailure {
  return RULES.find(([pattern]) => pattern.test(errorText))?.[1] || UNKNOWN
}
