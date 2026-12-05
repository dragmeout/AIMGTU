"""Calibrate relevance thresholds of config/grounding.json on the real index.

Run after `start` (Ollama with qwen3-embedding must be running):
    runtime\\python\\python.exe tools\\calibrate_grounding.py
Prints the best cosine score for questions that ARE covered by the knowledge base
and for questions that are NOT, plus which of them pass the current thresholds.
A good threshold lies between the two groups. Results: reports/grounding-calibration.json
"""
import json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from mgtu_mcp import knowledge as kb

IN_DOMAIN=['Как оформить академический отпуск?','Какие правила проживания в общежитии?','Как получить повышенную стипендию?',
 'Как проходит промежуточная аттестация?','Как перевестись на другое направление?','Где получить справку об обучении?',
 'Как работает пропускной режим в университете?','Как устроена государственная итоговая аттестация?','Как оформить материальную помощь студенту?',
 'Какое расписание звонков в МГТУ?','Чем занимается центр карьеры?','Как пользоваться электронной библиотекой?']
OUT_OF_DOMAIN=['Какая столица Австралии?','Как приготовить борщ?','Сколько стоит обучение в Гарварде?','Кто выиграл чемпионат мира по футболу?',
 'Как поменять масло в автомобиле?','Какая погода будет завтра в Москве?','Напиши стихотворение про осень','Как установить Windows 11?',
 'Сколько спутников у Юпитера?','Какой курс доллара сегодня?','Как вылечить простуду?','Рецепт пиццы маргарита']

def best(question):
    r=kb.search_documents(question,limit=3)
    top=r['results'][0] if r['results'] else {}
    return {'question':question,'score':top.get('score'),'keyword_overlap':top.get('keyword_overlap'),'passes':r['found'],'top':top.get('citation','')[:160]}

if __name__=='__main__':
    started=time.monotonic();policy=kb.grounding_policy()
    inside=[best(q) for q in IN_DOMAIN];outside=[best(q) for q in OUT_OF_DOMAIN]
    lo=min(x['score'] for x in inside);hi=max(x['score'] for x in outside)
    report={'policy':{k:policy[k] for k in ['kb_min_score','kb_min_score_with_keywords','kb_min_keyword_overlap']},
            'in_domain':inside,'out_of_domain':outside,
            'in_domain_pass_rate':sum(x['passes'] for x in inside)/len(inside),
            'out_of_domain_false_pass':sum(x['passes'] for x in outside)/len(outside),
            'min_in_domain_score':lo,'max_out_of_domain_score':hi,
            'suggested_kb_min_score':round((lo+hi)/2,3) if lo>hi else None,
            'seconds':round(time.monotonic()-started,1)}
    out=ROOT/'reports/grounding-calibration.json';out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    for group in ['in_domain','out_of_domain']:
        print('\n'+group)
        for x in report[group]:print(f"  {x['score']:.3f}  kw={x['keyword_overlap']:.2f}  {'PASS' if x['passes'] else '----'}  {x['question']}")
    print(f"\nВ базе прошло: {report['in_domain_pass_rate']:.0%}; вне базы ошибочно прошло: {report['out_of_domain_false_pass']:.0%}")
    print('Предлагаемый kb_min_score:',report['suggested_kb_min_score'] or 'группы пересекаются — опирайтесь на порог с ключевыми словами')
    print('Отчёт:',out)
