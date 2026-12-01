"""Probe candidate ATS slugs and report which return live boards."""
import sys, httpx, concurrent.futures as cf
C = ["celonis","n26","getyourguide","sumup","taxfix","contentful","mambu","tier","forto","sennder","wefox","parloa","helsing","enpal","grover","flix","scalablecapital","solaris","babbel","pitch","deepl","raisin","billie","moonfare","auto1","omio","personio","trade-republic","traderepublic","tradeliance","flixbus","blinkist","commercetools","cognigy","celonis","staffbase","lilium","quantum-systems","isaraerospace","marketlinkedcom","signavio","trustpilot","adjust","sonar","wayfair","datagrail","gorillas","knowunity","cleverreach","fonoa","jedox","dealfront","simplesurance","ledgy","upvest","mondu","pleo","tink","klarna","legalfly","swile","alan","qonto","spendesk","payfit","mirakl","contentsquare","doctolib","backmarket","ledger","algolia","sorare","lydia","ornikar","aircall","dataiku","lemonway","getsafe","finn","choco","knuspr","wunderflats","coachhub","vivid-money","vivid","moss","mobimeo","unzer","ottonova","cargoone","cargo-one","sennder-gmbh","tado","pliant","payone","contabo","hivebuzz","personio-se","zenjob","wolt","bolt","pipedrive","veriff","glia","bolt-eu","spotify","soundcloud","rocket-internet","scout24","trivago","idealo","mindsphere","teamviewer","datadog","ada","homeday","heyflow","lano","bryter","stackit","aleph-alpha","openai"]
C = list(dict.fromkeys(C))
def probe(s):
    out=[]
    for ats,url in (("greenhouse",f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs"),("lever",f"https://api.lever.co/v0/postings/{s}?mode=json"),("ashby",f"https://api.ashbyhq.com/posting-api/job-board/{s}")):
        try:
            r=httpx.get(url,timeout=20)
            if r.status_code==200:
                d=r.json()
                n=len(d.get("jobs",d.get("data",d))) if isinstance(d,dict) else len(d)
                if n: out.append((s,ats,n))
        except Exception: pass
    return out
with cf.ThreadPoolExecutor(12) as ex:
    for res in ex.map(probe,C):
        for s,a,n in res: print(f"{s},{a},{n}")
