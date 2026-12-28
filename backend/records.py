"""Synthetic dispatch records for reproducible follow-up and cache checks."""
import random
from time import monotonic
from .contracts import AppError, PromptMessage


def fixture(count):
    rng=random.Random(619)
    sites=("Lincoln","Kearney","Fremont","Norfolk","Beatrice","Hastings","York")
    goods=("binding clips","oak desks","spare cables","paper towels","coffee","labels","notebooks")
    events=("held for pickup","moved to receiving","delivered before noon","received with one missing box")
    lines=[]
    targets={}
    for i in range(count):
        number=80000+i
        code=f"{rng.choice('ABCDEFGHJKLMNPQRSTUVWXYZ')}{rng.randrange(1000,9999)}"
        lines.append(f"Dispatch {number} to {rng.choice(sites)}. {rng.randint(1,50)} boxes of "
                     f"{rng.choice(goods)}, {rng.choice(events)}. Receipt {code}.")
        targets[number]=code
    first,second=80000+count//4,80000+count*3//4
    def ask(key):
        return f"Return only the receipt code for dispatch {key}."
    return ("Dispatch ledger, December.\n"+"\n".join(lines)+"\n"+ask(first),ask(second),
            [targets[first],targets[second]])


async def prepare(provider,settings,target):
    count=max(5,target//25)
    for _ in range(6):
        text,follow,expected=fixture(count)
        size=await provider.count_prompt([PromptMessage(role="user",content=text)],settings)
        if not size:
            raise AppError("Record retrieval requires provider token counting.",422)
        if target*.94<=size<=target+48:
            return text,follow,expected,size
        count=max(5,int(count*target/size))
    raise AppError("Could not fit records into the target window.",422)


async def measure(row,provider,settings):
    start=monotonic()
    messages=[]
    row["turns"]=[]
    answers=[]
    for question,expected in zip((row["prompt"],row["follow"]),row["expected"]):
        messages.append(PromptMessage(role="user",content=question))
        answer=""
        turn={"finish":None}
        began=monotonic()
        async for event in provider.stream(messages,settings):
            if event.type=="answer":
                if (event.text or "").strip():
                    turn.setdefault("first_answer_ms",round((monotonic()-began)*1000,2))
                answer+=event.text or ""
            elif event.type=="metrics":
                turn.update({k:v.value for k,v in event.metrics.items()})
            elif event.type=="finished":
                turn["finish"]=event.finish_reason
        turn["elapsed_ms"]=round((monotonic()-began)*1000,2)
        turn["correct"]=answer.strip()==expected and turn["finish"]=="stop"
        row["turns"].append(turn)
        answers.append(answer)
        messages.append(PromptMessage(role="assistant",content=answer))
        if not answer.strip() or turn["finish"]!="stop":
            break
    row.update(elapsed_ms=round((monotonic()-start)*1000,2),rounds=len(answers),answer=answers,
               success=len(answers)==2 and all(t["correct"] for t in row["turns"]))
    if "first_answer_ms" in row["turns"][0]:
        row["first_answer_ms"]=row["turns"][0]["first_answer_ms"]
    for key in ("input_tokens","output_tokens","reasoning_tokens","cached_tokens","draft_tokens","accepted_draft_tokens"):
        if all(type(turn.get(key)) in (int,float) and 0 <= turn[key] <= 1e12 for turn in row["turns"]):
            row[key]=sum(turn[key] for turn in row["turns"])
