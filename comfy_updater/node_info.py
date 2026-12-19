from __future__ import annotations

from .comfy_queue import LOCAL_AI_NODE
from .local_ai import run_node

NAMING_AI_DESCRIPTION = (
    "Used by Warp Studio itself to name models with the local AI chosen in its settings. "
    "It does nothing useful in a workflow."
)


class CivitaiUpdaterStatusNode:
    @classmethod
    def INPUT_TYPES(cls):  # noqa: N802 - ComfyUI naming convention
        return {"required": {}}

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("status",)
    FUNCTION = "status"
    CATEGORY = "Civitai Updater"

    def status(self):
        return ("Civitai Updater plugin loaded",)


class NamingAINode:
    """Asks the local AI of Warp Studio's settings from inside ComfyUI's queue (see local_ai.py)."""

    @classmethod
    def INPUT_TYPES(cls):  # noqa: N802 - ComfyUI naming convention
        text = ("STRING", {"default": "", "multiline": True})
        return {
            "required": {
                "model": ("STRING", {"default": ""}),
                "system_prompt": text,
                "messages": text,
                "max_lengths": ("STRING", {"default": "[]"}),
            }
        }

    RETURN_TYPES = ()
    FUNCTION = "ask"
    CATEGORY = "Civitai Updater"
    DESCRIPTION = NAMING_AI_DESCRIPTION
    OUTPUT_NODE = True
    DEV_ONLY = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):  # noqa: N802 - ComfyUI naming convention
        # Never the answer of an earlier job: the settings may name another model by now.
        return float("nan")

    def ask(self, model, system_prompt, messages, max_lengths):
        return {"ui": {"text": run_node(model, system_prompt, messages, max_lengths)}}


NODE_CLASS_MAPPINGS = {
    "CivitaiUpdaterStatus": CivitaiUpdaterStatusNode,
    LOCAL_AI_NODE: NamingAINode,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "CivitaiUpdaterStatus": "Civitai Updater Status",
    LOCAL_AI_NODE: "Warp Studio Naming AI (internal)",
}


async def comfy_entrypoint():
    from comfy_api.latest import ComfyExtension, io

    class CivitaiUpdaterStatusNodeV3(io.ComfyNode):
        @classmethod
        def define_schema(cls) -> io.Schema:
            return io.Schema(
                node_id="CivitaiUpdaterStatus",
                display_name="Civitai Updater Status",
                category="Civitai Updater",
                description="Reports whether the Civitai Updater plugin loaded.",
                inputs=[],
                outputs=[
                    io.String.Output("status"),
                ],
            )

        @classmethod
        def execute(cls) -> io.NodeOutput:
            return io.NodeOutput("Civitai Updater plugin loaded")

    class NamingAINodeV3(io.ComfyNode):
        @classmethod
        def define_schema(cls) -> io.Schema:
            return io.Schema(
                node_id=LOCAL_AI_NODE,
                display_name=NODE_DISPLAY_NAME_MAPPINGS[LOCAL_AI_NODE],
                category="Civitai Updater",
                description=NAMING_AI_DESCRIPTION,
                inputs=[
                    io.String.Input("model", default=""),
                    io.String.Input("system_prompt", default="", multiline=True),
                    io.String.Input("messages", default="", multiline=True),
                    io.String.Input("max_lengths", default="[]"),
                ],
                outputs=[],
                is_output_node=True,
                is_dev_only=True,
            )

        @classmethod
        def fingerprint_inputs(cls, **kwargs):
            return float("nan")  # see NamingAINode.IS_CHANGED

        @classmethod
        def execute(cls, model, system_prompt, messages, max_lengths) -> io.NodeOutput:
            return io.NodeOutput(
                ui={"text": run_node(model, system_prompt, messages, max_lengths)}
            )

    class CivitaiUpdaterExtension(ComfyExtension):
        async def get_node_list(self) -> list[type[io.ComfyNode]]:
            return [CivitaiUpdaterStatusNodeV3, NamingAINodeV3]

    return CivitaiUpdaterExtension()
