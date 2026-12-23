import re

def forecast(settings,log,elapsed,complete=False):
    """Count only runs accepted by the manager. Estimate unannounced work."""
    parts=log.split('OPTIMISATION ITERATION NO.')
    completed=log.count('completed by agent')
    if complete:
        return completed,completed,100.,0
    default_jac=sum(bool(row[1]) for row in settings['params'])
    trials=settings['trials'] or max(3,settings['agents'])
    plan=max(1,parts[0].count('completed by agent'))
    for index,section in enumerate(parts[1:],1):
        if index<len(parts)-1:
            plan+=section.count('completed by agent')
            continue
        jac,_,tests=section.partition('Testing parameter upgrades')
        sizes=re.findall(r'Calculating Jacobian matrix: running model\s+(\d+)',jac)
        if sizes:default_jac=int(sizes[-1])
        plan+=max(sum(map(int,sizes)) if sizes else default_jac,jac.count('completed by agent'))
        plan+=max(trials,tests.count('initiated using agent'),tests.count('completed by agent'))
    plan+=max(0,settings['iterations']-len(parts)+1)*(default_jac+trials)
    pct=100*completed/max(plan,1)
    remaining=elapsed*(plan-completed)/completed if 0<completed<plan else None
    return completed,plan,pct,remaining
