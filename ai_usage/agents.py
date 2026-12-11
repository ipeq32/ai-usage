"""Names and chart colours for the agents whose token logs are read.

Colour follows the agent, never its rank: Codex and Claude keep the first two slots of the
validated categorical palette (see DESIGN.md), every other agent gets the next free slot in a
fixed preference order among the agents this installation has ever recorded. A filter or a
shorter period therefore never repaints an agent. Agents past the last slot share the neutral
"other" series in charts and keep their own name everywhere else.
"""

NAMES = {
    'claude': 'Claude Code', 'codex': 'Codex', 'gemini': 'Gemini CLI', 'qwen': 'Qwen Code',
    'opencode': 'OpenCode', 'crush': 'Crush', 'amp': 'Amp', 'droid': 'Factory Droid',
    'kimi': 'Kimi CLI', 'copilot': 'Copilot CLI', 'goose': 'Goose', 'cline': 'Cline',
    'roo': 'Roo Code', 'kilo': 'Kilo CLI', 'kilocode': 'Kilo Code', 'codebuff': 'Codebuff', 'pi': 'Pi',
    'cursor': 'Cursor', 'zed': 'Zed', 'mux': 'Xum (Mux)', 'kode': 'Kode',
}
ROUTES = {
    'direct': 'Doğrudan', 'proxy': 'Yönlendirici', 'omniroute': 'OmniRoute', '9router': '9Router',
    'fcc': 'Free Claude Code', 'cliproxyapi': 'CLIProxyAPI', 'litellm': 'LiteLLM', 'openrouter': 'OpenRouter',
    'ollama': 'Ollama', 'lmstudio': 'LM Studio', 'bedrock': 'Amazon Bedrock', 'vertex': 'Vertex AI',
    'azure': 'Azure OpenAI', 'ccr': 'Claude Code Router', 'newapi': 'New API', 'oneapi': 'One API',
    'bifrost': 'Bifrost', 'anthropic': 'Anthropic', 'openai': 'OpenAI', 'google': 'Google',
    'amazon-bedrock': 'Amazon Bedrock', 'deepseek': 'DeepSeek', 'llama.cpp': 'llama.cpp', 'mistral': 'Mistral',
    'opencode': 'OpenCode', 'vercel_ai_gateway': 'Vercel AI Gateway', 'x_ai': 'xAI',
}
SLOTS = 6                    # categorical slots validated for both themes
FIXED = {'codex': 0, 'claude': 1}
PREFERENCE = ('gemini', 'opencode', 'qwen', 'copilot', 'amp', 'droid', 'kimi', 'crush', 'goose',
              'cline', 'roo', 'kilo', 'kilocode', 'codebuff', 'pi', 'cursor', 'zed', 'mux', 'kode')
OTHER = 'other'


# provider ids routers report, as the providers spell themselves
PROVIDERS = {'claude': 'Claude', 'anthropic': 'Anthropic', 'codex': 'Codex', 'openai': 'OpenAI',
             'gemini': 'Gemini', 'google': 'Google', 'antigravity': 'Antigravity', 'qwen': 'Qwen',
             'kimi': 'Kimi', 'moonshot': 'Moonshot', 'zai': 'Z.ai', 'glm': 'GLM', 'minimax': 'MiniMax',
             'deepseek': 'DeepSeek', 'openrouter': 'OpenRouter', 'copilot': 'GitHub Copilot',
             'github': 'GitHub', 'cursor': 'Cursor', 'kiro': 'Kiro', 'xai': 'xAI', 'grok': 'Grok',
             'mistral': 'Mistral', 'groq': 'Groq', 'ollama': 'Ollama', 'iflow': 'iFlow',
             'siliconflow': 'SiliconFlow', 'stepfun': 'StepFun', 'together': 'Together AI', 'fireworks': 'Fireworks AI',
             'huggingface': 'Hugging Face', 'deepinfra': 'DeepInfra', 'chutes': 'Chutes', 'novita': 'Novita AI',
             'nanogpt': 'NanoGPT', 'requesty': 'Requesty', 'aihubmix': 'AIHubMix', 'zenmux': 'ZenMux',
             'windsurf': 'Windsurf'}


def route_name(route):
    return ROUTES.get(route, route)


def name(agent):
    return NAMES.get(agent, agent.replace('-', ' ').replace('_', ' ').title() if agent else '?')


def slots(known):
    """{agent: slot index} for the agents that get a colour of their own."""
    known = set(known)
    taken = {agent: slot for agent, slot in FIXED.items()}
    free = [slot for slot in range(SLOTS) if slot not in taken.values()]
    rest = [agent for agent in PREFERENCE if agent in known]
    rest += sorted(agent for agent in known if agent not in taken and agent not in rest)
    for agent in rest:
        if not free:
            break
        taken[agent] = free.pop(0)
    return taken


def series(present, slot_map):
    """Chart series for the agents present in a period: coloured agents in slot order, then
    ``other`` when any present agent has no slot."""
    coloured = sorted((agent for agent in present if agent in slot_map), key=slot_map.get)
    return coloured + ([OTHER] if any(agent not in slot_map for agent in present) else [])
