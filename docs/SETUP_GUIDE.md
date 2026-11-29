# CoFoundry AI — local setup guide (A to Z, Hinglish)

Ye guide **Windows + PowerShell** ke liye hai. Is machine pe Node, Python, MongoDB 9.0, mongosh aur
Docker Desktop pehle se installed hain, aur `apps/api/.venv` aur `services/speech/.venv` bhi ban
chuke hain. Nayi machine pe bhi yahi steps chalenge, bas Step 0 ke installs pehle karne honge.

**Short mein:** Docker **zaroori nahi** hai. Paid API bhi kuch nahi chahiye. Sirf MongoDB (replica
set mode mein) aur ek `.env` file chahiye. AI interview ke liye ek free Groq key lagegi.

| Cheez                 | Zaroori?                           | Kis kaam ki                             | Paisa          |
| --------------------- | ---------------------------------- | --------------------------------------- | -------------- |
| MongoDB (replica set) | **Haan**                           | Saara data, Berry ledger (transactions) | Free           |
| `.env` file           | **Haan**                           | Saari settings                          | —              |
| Groq API key (LLM)    | Interview ke liye haan             | AI interviewer + evaluator              | Free tier      |
| Speech service        | Optional                           | Voice answers, server ki awaaz          | Free, local    |
| Razorpay              | Optional (mock already chalta hai) | Asli test-mode checkout                 | Test mode free |
| Judge0 (code run)     | Optional, abhi skip karo           | Coding round mein code chalana          | Free, alag VM  |
| Docker                | Optional                           | Sirf MongoDB ka alternative, ya Judge0  | Free           |

---

## Step 0 — Tools check karo (ek baar)

PowerShell kholo aur project folder mein jao:

```powershell
cd <repo folder>   # jahan project clone kiya, jaise D:\projects\COFOUNDRY-AI
node -v        # v22.13 ya upar chahiye (is machine pe v24)
python --version   # 3.12 ya upar (is machine pe 3.14)
mongosh --version
```

Kuch missing ho to install karo: Node.js (nodejs.org, LTS), Python (python.org, install ke time
"Add to PATH" tick karo), MongoDB Community Server + mongosh (mongodb.com).

## Step 1 — Dependencies install karo

```powershell
npm install
npm run api:setup
```

- `npm install` web app, shared package aur tools install karta hai.
- `npm run api:setup` `apps/api/.venv` banata hai aur Python packages (FastAPI etc.) install karta hai.
  Agar `.venv` pehle se hai to ye bas update kar dega.

## Step 2 — `.env` file banao

```powershell
Copy-Item .env.example .env
```

Abhi isme kuch badalne ki zaroorat nahi. Defaults local ke liye safe hain: mock payments, emails
files mein, demo mode on. AI wali settings Step 6 mein bharenge.

> **Kabhi mat karna:** `.env` ko git mein commit mat karna. Isme secrets aayenge. `.gitignore`
> already isse ignore karta hai.

## Step 3 — MongoDB ko replica set banao (sabse important)

Berry wallet aur payments MongoDB **transactions** use karte hain, aur transactions sirf replica set
pe chalte hain. Is machine pe MongoDB Windows service chal rahi hai, par replica set mode off hai.
Ye ek baar karna hai.

**Option A (recommended): existing Windows service use karo**

1. **PowerShell ko "Run as Administrator"** se kholo.
2. Config file kholo:

   ```powershell
   notepad "C:\Program Files\MongoDB\Server\9.0\bin\mongod.cfg"
   ```

3. Usme ye line dhundo:

   ```yaml
   #replication:
   ```

   Aur usko inse replace karo (spaces dhyan se, YAML hai; `replSetName` ke aage 2 spaces):

   ```yaml
   replication:
     replSetName: rs0
   ```

   `net:` section mein `bindIp: 127.0.0.1` hi rehne do. Isse **0.0.0.0 mat karna**, warna network
   pe koi bhi database padh sakta hai.

4. Save karo, phir service restart karo (Admin PowerShell mein):

   ```powershell
   Restart-Service MongoDB
   ```

5. Replica set start karo (normal PowerShell bhi chalega):

   ```powershell
   mongosh --eval "rs.initiate({_id:'rs0',members:[{_id:0,host:'127.0.0.1:27017'}]})"
   ```

6. Check karo. Ye `1` print karna chahiye (kuch second lag sakte hain):

   ```powershell
   mongosh --quiet --eval "rs.status().ok"
   ```

**Option B: Docker se MongoDB** (sirf tab jab Option A na karna ho)

Pehle Docker Desktop kholo aur "Engine running" ka wait karo. Port 27017 pe Windows wali MongoDB
service already baithi hai, to pehle usse rokna padega (Admin PowerShell):

```powershell
Stop-Service MongoDB
Set-Service MongoDB -StartupType Manual   # taaki restart pe wapas na aaye
docker run -d -p 127.0.0.1:27017:27017 --name cofoundry-mongo mongo:8 --replSet rs0
docker exec cofoundry-mongo mongosh --eval "rs.initiate({_id: 'rs0', members: [{_id: 0, host: '127.0.0.1:27017'}]})"
```

> **Kabhi mat karna:** `-p 27017:27017` (bina `127.0.0.1:` ke) mat likhna. Is container mein
> password nahi hai, aur bina `127.0.0.1:` ke database poore network pe khul jaata hai.

Docker wale Mongo ko baad mein start karne ke liye: `docker start cofoundry-mongo`.

`.env` mein `MONGODB_URI=mongodb://127.0.0.1:27017/cofoundry?replicaSet=rs0` already sahi hai,
dono options ke liye.

## Step 4 — Database tables (migrations) aur demo data

```powershell
npm run db:migrate
npm run db:seed
```

- `db:migrate` collections aur indexes banata hai.
- `db:seed` demo accounts, profiles aur ek demo brief (PayPilot) daalta hai. Isse dobara chalana
  safe hai.

**Demo logins** (password: `cofoundry-demo-2026`, jo `.env` ke `SEED_DEMO_PASSWORD` mein hai):

| Role       | Email                                                                                           |
| ---------- | ----------------------------------------------------------------------------------------------- |
| Founder    | `founder@demo.cofoundry.test`                                                                   |
| Candidates | `asha@`, `dev@`, `isha@`, `kabir@`, `mira@`, `nila@`, `hidden@` (sab `...@demo.cofoundry.test`) |
| Moderator  | `moderator@demo.cofoundry.test`                                                                 |

Ye shared demo accounts hain. Inhe kisi real insaan ke liye use mat karna.

## Step 5 — App chalao

```powershell
npm run dev
```

Ye ek saath teen cheezein start karta hai:

- **API** (FastAPI) port 5000 pe;
- **Web app** <http://localhost:5173> pe (browser mein yahi kholna hai);
- **Speech service**, agar Step 7 kiya hai. Nahi kiya to bas ek "Not started" message aayega, jo
  theek hai.

Rokne ke liye terminal mein `Ctrl + C` dabao.

Is point pe ye sab kaam karega: login, sign-up, briefs, matching, offers, Berry wallet (mock
checkout, asli paisa nahi), plan, admin aur moderation. **AI interview abhi start nahi hoga**,
uske liye Step 6 karo.

**Nayi sign-up ka email kahan milega?** Local mein email bheja nahi jaata, file ban jaati hai:
`apps\api\var\outbox\*.eml`. Usse double-click karke kholo aur verification link pe click karo.

**Admin account banao** (admin console ke liye):

```powershell
node scripts/api.mjs create-admin admin@example.com "Admin Name"
```

Ye password poochega. Baad mein app ke "Account security" page pe jaake two-step verification
(Google Authenticator) on kar sakte ho.

## Step 6 — AI interview ke liye Groq key (free)

1. <https://console.groq.com> pe sign up karo → **API Keys** → **Create API Key**. Key `gsk_` se
   shuru hogi. Ise kisi ko mat dikhana.
2. <https://console.groq.com/docs/models> pe check karo ki neeche wale models abhi available hain.
3. `.env` mein ye lines aise badlo:

   ```env
   LLM_PROVIDER=groq
   LLM_API_KEY=gsk_...tumhari-key...
   LLM_INTERVIEWER_MODEL=llama-3.3-70b-versatile
   LLM_EVALUATOR_MODEL=openai/gpt-oss-120b
   ```

4. `npm run dev` ko `Ctrl + C` se rok ke dobara chalao. `.env` sirf start pe padhi jaati hai.

Ab founder candidate ko interview invite kar sakta hai aur interview chalega. Pehle 3 interview
requests free hain, uske baad plan lena padega (mock checkout se).

## Step 7 — Voice ke liye speech service (optional, free, local)

```powershell
npm run speech:setup
```

Ye `services/speech/.venv` set karta hai, voice aur Whisper model download karta hai (lagbhag
0.5 GB, pehli baar time lagega), aur `.env` mein `SPEECH_PROVIDER=http`, `SPEECH_SERVICE_URL` aur
ek naya `SPEECH_SERVICE_TOKEN` khud likh deta hai. Uske baad `npm run dev` isse apne aap start
karega.

Ise skip kiya to answers type karke diye jaayenge, aur sawaal browser ki apni awaaz mein padhe
jaayenge.

Mic aur camera sirf `http://localhost:5173` (ya kisi https address) pe chalenge. `http://192.168...:5173` jaise LAN
address pe browser mic block kar deta hai.

## Step 8 — Razorpay (optional — abhi mock hi kaafi hai)

`.env.example` mein `RAZORPAY_MODE=mock` hai (code ka apna default `disabled` hai, isliye `.env` zaroori hai): checkout ek "test" screen dikhata hai, asli paisa nahi jaata, aur
poora Berry flow chalta hai. **Local development ke liye yahi rakho.**

Asli Razorpay **test mode** try karna ho:

1. <https://dashboard.razorpay.com> pe account banao, upar se **Test Mode** on karo →
   **Account & Settings → API Keys → Generate Test Key**.
2. `.env` mein:

   ```env
   RAZORPAY_MODE=test
   RAZORPAY_KEY_ID=rzp_test_...
   RAZORPAY_KEY_SECRET=...secret...
   RAZORPAY_WEBHOOK_SECRET=...koi bhi 32+ random characters...
   ```

   Random secret banane ke liye:
   `python -c "import secrets;print(secrets.token_urlsafe(32))"`

3. `npm run dev` restart karo.

Dhyan rakhna:

- Ye integration **ab tak sirf mock pe test hua hai**. Test keys ke saath ye pehli baar chalega, to
  koi problem aaye to note karke batana.
- Webhooks ke liye public HTTPS URL chahiye, jo localhost pe nahi milta. Wo staging server pe
  karna hai (`docs/operations/RUNBOOK.md` §7 ki checklist).
- **Kabhi mat karna:** local pe `RAZORPAY_MODE=live` ya `rzp_live_` keys mat daalna. App unhe
  refuse bhi karega.
- **Kabhi mat karna:** `BERRY_WITHDRAWALS_ENABLED=true` mat karna, jab tak RBI/legal ka decision
  na ho jaaye.

## Step 9 — Judge0 code execution (abhi skip karo)

Coding round mein code asli mein chalane ke liye Judge0 CE (≥ 1.13.1) chahiye, aur wo **alag Linux
VM pe Docker ke saath** chalna chahiye, is laptop pe nahi. Uske workers privileged chalte hain.
Iske bina app chalega, bas report mein coding score nahi aayega. Jab karna ho to
`docs/architecture/CODE_EXECUTION.md` follow karo, aur phir `.env` mein
`CODE_EXECUTION_PROVIDER=judge0`, `JUDGE0_URL` aur `JUDGE0_AUTH_TOKEN` set karo.

## Step 10 — Sab sahi hai, ye check karo (optional)

```powershell
npm run verify           # format, lint, typecheck, saare tests, build (~10 min)
npm run e2e:install      # sirf pehli baar: Playwright ka Chromium
npm run test:e2e         # browser end-to-end tests (~2 min)
```

Tests apna khud ka temporary MongoDB chalate hain, tumhara data nahi chhoote.

---

## Roz ka kaam (Steps 0–4 ek hi baar)

```powershell
cd <repo folder>   # jahan project clone kiya, jaise D:\projects\COFOUNDRY-AI
# Option B wale: docker start cofoundry-mongo
npm run dev
# browser: http://localhost:5173
```

`git pull` ke baad naye changes aaye hon to: `npm install`, `npm run api:setup`, `npm run db:migrate`.

## Problem aaye to

| Problem                                                               | Kya karo                                                                                                              |
| --------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Error mein "replica set", "transaction" ya "server selection timeout" | Step 3 dobara check karo: `mongosh --quiet --eval "rs.status().ok"` ko `1` dena chahiye                               |
| `rs.initiate` bole "already initialized"                              | Theek hai, replica set pehle se bana hua hai                                                                          |
| Port 5000 / 5173 / 27017 already in use                               | Purana `npm run dev` band karo. Kaun baitha hai dekhne ke liye: `netstat -ano \| findstr :5000`                       |
| `apps/api/.venv is missing`                                           | `npm run api:setup`                                                                                                   |
| "pending migrations"                                                  | `npm run db:migrate`                                                                                                  |
| Interview start nahi hota                                             | Step 6: `LLM_PROVIDER=groq`, key aur dono model names bharo, phir restart                                             |
| Speech "Not started"                                                  | Step 7 (`npm run speech:setup`). Ya ignore karo, typed answers chalenge                                               |
| Sign-up ke baad verification email nahi aaya                          | `apps/api/var/outbox` folder ki `.eml` file kholo                                                                     |
| Login baar baar galat hone pe ruk gaya                                | Rate limit hai (5 galat try = 15 minute). 15 minute ruk ke try karo, ya server restart karo (limits memory mein hain) |
| Startup pe settings ki list ke saath refuse                           | Message mein har problem likhi hoti hai. Mostly public URL, live keys ya galat value. `.env` theek karo               |
| Docker: "failed to connect to the docker API"                         | Docker Desktop kholo aur "Engine running" ka wait karo. Option A use kar rahe ho to Docker ki zaroorat hi nahi hai    |

## Kya NAHI karna (summary)

- `.env` commit mat karna, aur API keys kisi chat ya screenshot mein mat daalna.
- MongoDB ko `0.0.0.0` pe ya bina `127.0.0.1:` ke Docker port pe mat kholna.
- Local pe `RAZORPAY_MODE=live` ya live keys mat daalna.
- `BERRY_WITHDRAWALS_ENABLED=true` mat karna.
- Demo password ya demo accounts real users ke liye use mat karna.
- `npm run dev:legacy-server` (purana Express backend) mat chalana. Ab wo use nahi hota.
- Judge0 ko apne laptop ya API wali machine pe mat chalana.
- `npm run db:seed -- --reset` sochke chalana: ye demo data delete karke dobara banata hai.

## Server pe deploy (baad mein)

Production setup alag hai: HTTPS, `NODE_ENV=production`, SMTP, `DATA_ENCRYPTION_KEY`,
authenticated MongoDB replica set, aur Razorpay webhooks. Iske liye README ka "Run → Production"
section, `docs/operations/production.env.example` aur `docs/operations/RUNBOOK.md` follow karo.
Live paisa lene se pehle `docs/RELEASE_READINESS.md` ki "Before going live" checklist poori karo.
