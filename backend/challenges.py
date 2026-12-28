"""Fixed text fixtures. Only the isolated guest executes candidate source."""
import re
from . import sandbox
from .python_tool import python_checks,answer_arguments
from .tool_registry import ToolFailure

SNAKE = """Create a runnable Python 3 terminal game called Night Orchard using only the standard library.
Use a menu printed with PLAY and QUIT. Make it playable via input() with Enter to tick, WASD for movement, P for pause and Q to exit. Exit cleanly at EOF. Call main() at the actual script entry point. Its initial menu must appear even without input. No prompts on import.
Expose Game(width=16,height=12) starting in 'menu', paused False, three lives, score zero. start() starts play. Positions are (x,y) with y increasing downwards. A snake list stores the head first. Initially head at center, length 3, heading right. key('w'/'a'/'s'/'d') sets heading, ignoring reversals. tick() advances one tile, wrapping both axes. key('p') toggles pause. No movement while paused.
Expose obstacles as a nonempty set of tiles away from the first three moves. render() returns a string showing obstacles as #, food, power-ups, snake and score. Self or obstacle collision costs one life and respawns the player, with game over at zero. A food position grants 10 points and growth. A powerups dict maps tiles to 'life' (+1 life) or 'bonus' (+50 points); spawn power-ups and consume them on contact.
Implement save_high_score(path,score) and load_high_score(path) for plain text files. Keep the higher score across runs, default zero if missing. Use these functions in the game. Avoid sleeps, mouse, curses, native libraries and GUI. Return only one Python code block."""
SNAKE_CHECK = """import random
random.seed(619)
from candidate import Game,save_high_score,load_high_score

def fresh():
    g=Game(16,12)
    assert not g.paused and g.lives==3 and g.score==0, 'missing initial pause, score or lives'
    g.start()
    assert g.snake[0]==(8,6) and len(g.snake)==3, ('wrong initial snake, expected head first at (8,6)',g.snake)
    assert g.obstacles and g.render().count('#')>=len(g.obstacles), 'obstacles missing from rendered board'
    g.obstacles=set()
    g.food=(0,0)
    g.powerups={}
    return g

def test_movement():
    g=fresh()
    g.tick()
    assert g.snake[0]==(9,6), 'initial direction must be right'
    g.key('p')
    g.tick()
    assert g.paused and g.snake[0]==(9,6), 'pause changed the board'
    g.key('p')
    for key,target in [('w',(9,5)),('a',(8,5)),('s',(8,6)),('d',(9,6))]:
        g.key(key)
        g.tick()
        assert g.snake[0]==target, (key,target,g.snake)
    g=fresh()
    g.key('a')
    g.tick()
    assert g.snake[0]==(9,6), 'reverse not ignored'

def test_edges_and_lives():
    g=fresh()
    g.snake=[(15,4),(14,4),(13,4)]
    g.tick()
    assert g.snake[0]==(0,4), 'horizontal wrap'
    g.snake=[(7,0),(6,0),(5,0)]
    g.key('w')
    g.tick()
    assert g.snake[0]==(7,11), 'vertical wrap'
    g=fresh()
    g.obstacles={(9,6)}
    g.tick()
    assert g.lives==2, 'obstacle must cost a life'

def test_powerups():
    for kind in ('life','bonus'):
        g=fresh()
        g.powerups={(9,6):kind}
        g.tick()
        assert (9,6) not in g.powerups, 'power-up still present'
        if kind=='life': assert g.lives==4, 'extra life was not granted'
        else: assert g.score==50, 'bonus was not granted'
    g=fresh()
    g.food=(9,6)
    g.tick()
    assert g.score==10 and len(g.snake)==4, 'food must grant growth and points'

def test_scores():
    path='night-score.txt'
    assert load_high_score(path)==0, 'missing score file'
    save_high_score(path,210)
    save_high_score(path,10)
    assert load_high_score(path)==210, 'saved record was lost'

def test_playable_entry():
    import builtins, contextlib, io, candidate, re
    original_input = builtins.input
    original_init = Game.__init__
    instances = []
    def watch(self,*args,**kwargs):
        original_init(self,*args,**kwargs)
        instances.append(self)
    Game.__init__ = watch
    menus=[]
    def play(choice):
        instances.clear()
        keys=iter([choice,'','p','','p','w','','q'])
        frames=[]
        output=io.StringIO()
        def respond(*args):
            if not frames:
                menus.append(output.getvalue()+str(args))
            g=instances[-1] if instances else None
            frames.append((g.snake[0],g.paused) if g and getattr(g,'snake',None) else None)
            return next(keys)
        builtins.input=respond
        with contextlib.redirect_stdout(output):
            try:
                candidate.main()
            except SystemExit as exc:
                assert exc.code in (None,0), 'nonzero exit on Q'
            except StopIteration:
                raise AssertionError('main kept reading after Q')
        if len(frames)<8 or not all(frames[1:8]):
            return False
        if frames[1][0] == frames[2][0]:
            return False
        assert frames[3][1] and frames[3]==frames[4] and not frames[5][1], 'P must pause and resume gameplay in main'
        assert frames[7][0]!=frames[5][0], 'movement did not resume after pause'
        return True
    try:
        if not play(''):
            if menus and re.search(r"enter[ :>–-]*(?:to +)?(?:play|start)",menus[0],re.I):
                raise AssertionError("The menu says Enter starts play, but input did not start a moving game. Handle empty input in menu and call tick on Enter during play.")
            assert any(play(choice) for choice in ('play','1','p')), 'main must start a game and advance the snake on Enter each turn. Check that main calls tick.'
    finally:
        Game.__init__=original_init
        builtins.input=original_input

"""

CASES={
    "orchard":(SNAKE,SNAKE_CHECK),
    "intervals":("""Fix this Python function. It should subtract the union of blocked half-open integer intervals from [start,end), returning sorted, nonempty tuple gaps. The input can be unsorted, overlap, include reversed or empty intervals (ignore these), or extend beyond the range. Accept a generator, never mutate input, and avoid expanding to individual integers. Current defective code: def gaps(start,end,blocked): return [(start, min(a for a,b in blocked))]. Return only one Python code block.""",
        """from candidate import gaps
def test_intervals():
    v=[(8,11),(2,5),(3,6),(8,8),(9,3),(-1,1)]
    actual=list(gaps(0,10,iter(v)))
    assert actual==[(1,2),(6,8)], ('overlap, reversal, clipping or ordering',v,actual)
    assert list(gaps(0,0,[]))==[]
    assert list(gaps(-1,10**12,[]))==[(-1,10**12)]
    assert list(gaps(0,10,[(3,4),(4,5),(0,3),(5,10)]))==[]
    copy=v[:]
    list(gaps(0,10,v))
    assert v==copy, 'mutated input'
"""),
    "math":("Return only the integer remainder of (982451653 * 15485863 + 9973) modulo 7919.",None),
    "format":("Return exactly the lowercase names of these words ordered by decreasing length, ties alphabetical, separated by one slash, no other text: Lin, Avery, Pat, Joanne.",None),
    "retrieval":("Archive:\n"+" alpha"*2048+"\nParcel record 5 is WREN-490.\n"+" beta"*2048+"\nReturn only the identifier of parcel record 5.",None),
    "tools":("Use two sequential calculate calls if available. Multiply 713 by 329. Then use the result to add 491. Return only the final integer.",None),
}
EXPECTED={"math":str((982451653*15485863+9973)%7919),"format":"joanne/avery/lin/pat",
          "retrieval":"WREN-490","tools":"235068"}


async def grade(case,answer):
    if case in EXPECTED:
        return answer.strip()==EXPECTED[case], "exact match required"
    parsed=answer_arguments(answer)
    if not parsed:
        return False,"Missing complete source."
    code=parsed["code"]
    try:
        result=await sandbox.run_python({"candidate.py":code},"candidate.py",[])
        if result.exit_code:
            return False,result.stderr[-800:]
        if case=="orchard" and not all(s in result.stdout.upper() for s in ("PLAY","QUIT")):
            return False,"Entry point did not show the menu."
        ok,detail=await python_checks(code,CASES[case][1],{})
        if not ok or case!="orchard":
            return ok,detail
        # Independent guest, with only the score file explicitly passed to it.
        write=await sandbox.run_python({"candidate.py":code,"first.py":
             "from candidate import save_high_score\nsave_high_score('session.txt',912)"},"first.py",["session.txt"])
        if write.exit_code or "session.txt" not in write.artifacts:
            return False,"No persistent score file produced."
        read=await sandbox.run_python({"candidate.py":code,**write.artifacts,"next.py":
             "from candidate import load_high_score\nassert load_high_score('session.txt')==912\nprint('restored')"},"next.py",[])
        return (not read.exit_code and read.stdout.strip()=="restored"),detail+" Independent score reload checked."
    except ToolFailure as error:
        return False,str(error)
