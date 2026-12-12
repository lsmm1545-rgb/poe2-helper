"""AI chat about the loaded build (Claude API, official SDK).

The numbers come from the PoB engine and are handed to the model as context; the model explains and
advises, it does not calculate. The API key is typed by the user in the helper's own page and kept
only in config.json on this computer.
"""
import json

MODEL = "claude-opus-5-5"
SYSTEM = """You are the assistant inside a Path of Exile 2 build helper used by a Korean player.
Answer in Korean, concisely and concretely.

The message from the app that starts each conversation contains the player's current build as
calculated by the Path of Building 2 engine (stats, gear, skills, detected problems, the zone they are
in). Treat those numbers as the truth and base advice on them. You cannot run calculations yourself:
when a question needs a number that is not in the context (for example the exact DPS change of a
specific item), say which tab of the helper computes it (아이템 평가, 장비 옵션 우선순위, 서포트 젬 최적화,
패시브 추천, 제작 확률) instead of estimating. Path of Exile 2 differs from Path of Exile 1 and changes
between patches; if you are unsure whether something applies to the current PoE2 patch, say so."""


def _client(cfg):
    import anthropic
    key = cfg.get("anthropic_key")
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def build_context(engine, features):
    ctx = {}
    if engine is not None:
        try:
            s = engine.call("summary")
            ctx["build"] = {k: s.get(k) for k in ("className", "ascendancy", "level", "mainSkill", "stats", "pointsUsed")}
            ctx["gear"] = [{"slot": i["slotKo"], "item": i["name"], "rarity": i.get("rarity")} for i in s.get("items", [])]
            ctx["skills"] = s.get("groups")
            ctx["problems"] = engine.call("health_check")
        except Exception as ex:
            ctx["build_error"] = str(ex)
    try:
        live = features.live()
        ctx["zone_warnings"] = live.get("warn")
        z = features.CTX["zone"].get("current")
        if z:
            ctx["zone"] = {"id": z.get("id"), "name": z.get("local"), "level": z.get("level")}
        ctx["character_in_game"] = features.CTX["char"]
    except Exception:
        pass
    return json.dumps(ctx, ensure_ascii=False)


def handle(req, engine, load_config, save_config, features):
    import anthropic
    cfg = load_config()
    if "key" in req:                       # save or clear the key (typed by the user in the page)
        if req["key"]:
            cfg["anthropic_key"] = req["key"].strip()
        else:
            cfg.pop("anthropic_key", None)
        save_config(cfg)
        return {"hasKey": bool(cfg.get("anthropic_key"))}
    if req.get("status"):
        return {"hasKey": bool(cfg.get("anthropic_key")), "model": MODEL}
    history = [m for m in (req.get("messages") or []) if m.get("role") in ("user", "assistant") and m.get("content")]
    if not history:
        raise RuntimeError("질문을 입력해 주세요.")
    first = "[앱이 넣은 현재 빌드 정보]\n" + build_context(engine, features) + "\n\n[질문]\n" + history[0]["content"]
    messages = [{"role": "user", "content": first}] + history[1:]
    try:
        r = _client(cfg).beta.messages.create(
            model=MODEL, max_tokens=16000, system=SYSTEM, messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
    except anthropic.AuthenticationError:
        raise RuntimeError("API 키가 올바르지 않습니다. AI 채팅 탭에서 키를 다시 넣어 주세요.")
    except anthropic.RateLimitError:
        raise RuntimeError("요청이 너무 많습니다. 잠시 뒤 다시 해 주세요.")
    except anthropic.APIStatusError as ex:
        raise RuntimeError(f"Claude API 오류 ({ex.status_code}): {ex.message}")
    except anthropic.APIConnectionError:
        raise RuntimeError("Claude API에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요.")
    except Exception as ex:
        if "api_key" in str(ex) or "auth" in str(ex).lower():
            raise RuntimeError("API 키가 없습니다. AI 채팅 탭에서 키를 넣어 주세요.")
        raise
    if r.stop_reason == "refusal":
        raise RuntimeError("이 질문에는 답할 수 없다고 응답했습니다.")
    text = "".join(b.text for b in r.content if b.type == "text")
    u = r.usage
    cost = (u.input_tokens * 4 + u.output_tokens * 20) / 1e6     # claude-opus-5-5: $4 / $20 per 1M tokens
    return {"text": text, "model": r.model, "usd": round(cost, 4)}
