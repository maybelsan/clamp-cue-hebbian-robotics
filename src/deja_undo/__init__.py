from hebbian_rua.client.llm.openai import OpenAIRobotTools #import OpenAIRobotTools from hebbian_rua.client.llm.openai example

robot_tools = OpenAIRobotTools(robot)
observation = await robot_tools.observe(wait_for_recovery=True)
response = await client.responses.create(
    model=model,
    instructions=instructions,
    tools=robot_tools.tools,
    input=[{"role": "user", "content": "Wave hello"}, observation.message],
    context_management=[{"type": "compaction"}],
    store=True,
)
turn = await robot_tools.execute(
    response, expected_revisions=observation.revisions, include_model_output=False
)