import { useState, useRef, useEffect, useCallback, useMemo } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { FundSeed, Exception, ApprovalRecord, Filing, IngestionFeed } from "./types";

// Theme
import { T, SANS } from "./theme/tokens";

// Data
import { TEAM } from "./data/team";
import { FUNDS_SEED, INITIAL_APPROVAL_STATE } from "./data/funds";
import { FUND_EXCEPTIONS } from "./data/exceptions";
import { BEVERLEY_FILINGS } from "./data/filings";
import { INGESTION_FEEDS } from "./data/feeds/gl";
import { TB_ROWS } from "./data/feeds/gl";
import { HOLDINGS } from "./data/feeds/holdings";
import { CAPITAL_ACTIVITY } from "./data/feeds/capitalActivity";
import { PR_001_SEED } from "./data/feeds/priceRef";
import { FX_001_SEED } from "./data/feeds/fxRates";
import { CP_001_SEED } from "./data/feeds/counterparties";
import { TA_001_SEED } from "./data/feeds/transferAgent";
import { DR_001_SEED } from "./data/feeds/derivatives";
import { LP_001_SEED } from "./data/feeds/limitedPartners";
import { TX_001_SEED } from "./data/feeds/tax";
import { RE_001_SEED } from "./data/feeds/realEstate";
import { OC_001_SEED } from "./data/feeds/operatingCompanies";

// Primitives
import { StyleInjector } from "./components/primitives/StyleInjector";

// AI
import { AILearningToast } from "./components/ai/AILearningToast";
import { AiParameterTuning } from "./components/ai/AiParameterTuning";

// Layout
import { GlobalHeader } from "./components/layout/GlobalHeader";

// Views
import { LoginScreen, type AuthPrincipal } from "./components/views/LoginScreen";
import { AuditorPortal } from "./components/views/AuditorPortal";
import { AiDataMappingScreen } from "./components/views/AiDataMappingScreen";
import { Dashboard } from "./components/views/Dashboard";
import { FundView } from "./components/views/FundView";
import { IngestionStatusWidget } from "./components/views/IngestionStatusWidget";
import { BeverleyFilingTracker } from "./components/views/BeverleyFilingTracker";
import { GlobalAuditLogView } from "./components/views/GlobalAuditLogView";
import { GlobalEntityManager } from "./components/views/GlobalEntityManager";
import { IntegrationsAndArchitectureHub } from "./components/views/IntegrationsAndArchitectureHub";
import { DataExchangeView } from "./components/views/DataExchangeView";
import { SchemaRegistryView } from "./components/views/SchemaRegistryView";
import { SchemaStudioView } from "./components/views/SchemaStudioView";
import { SecOnboardingView } from "./components/views/SecOnboardingView";
import { SidewinderWorkspace } from "./components/views/SidewinderWorkspace";
import { apiClient, getStoredAccessToken, setStoredAccessToken } from "./lib/api";
import { mapApiFundToFundSeed } from "./lib/fundMapper";

export default function App() {
  const qc = useQueryClient();
  const [view, setView] = useState("login");
  const [selectedFund, setSelectedFund] = useState<FundSeed | null>(null);
  const [selectedFundTab, setSelectedFundTab] = useState<string | null>(null);
  const [selectedFundDocId, setSelectedFundDocId] = useState<string | null>(null);
  const [showAIToast, setShowAIToast] = useState(false);
  const [showAiSettings, setShowAiSettings] = useState(false);
  const [currentUserId, setCurrentUserId] = useState<string | null>(null);
  const [realPrincipal, setRealPrincipal] = useState<AuthPrincipal | null>(null);
  const [activeSidewinderDocId, setActiveSidewinderDocId] = useState<string | null>(null);

  const isRealMode = Boolean(realPrincipal);

  const { data: realFunds = [], isLoading: realFundsLoading } = useQuery<FundSeed[]>({
    queryKey: ["funds"],
    enabled: isRealMode,
    queryFn: async () => {
      const { data } = await apiClient.GET("/api/v1/funds");
      return (data ?? []).map(mapApiFundToFundSeed);
    },
  });

  const [fundState, setFundState] = useState<Record<string, Exception[]>>(()=>{
    const s: Record<string, Exception[]> = {};
    Object.entries(FUND_EXCEPTIONS).forEach(([id, excs]) => { s[id] = [...excs]; });
    return s;
  });
  const [approvalState, setApprovalState] = useState<Record<string, ApprovalRecord>>(INITIAL_APPROVAL_STATE);
  const [fundSeeds, setFundSeeds] = useState<FundSeed[]>(FUNDS_SEED);
  const [mappingSession, setMappingSession] = useState<any>(null);
  const [feeds, setFeeds] = useState<IngestionFeed[]>(INGESTION_FEEDS);
  const [streak, setStreak] = useState(12);
  const [activeSchema, setActiveSchema] = useState<string | null>(null);

  const [filings, setFilings] = useState<Filing[]>(BEVERLEY_FILINGS);

  const [masterFeeds, setMasterFeeds] = useState<Record<string, any[]>>({
    gl_001: TB_ROWS,
    hd_001: HOLDINGS,
    ca_001: CAPITAL_ACTIVITY,
    pr_001: PR_001_SEED,
    fx_001: FX_001_SEED,
    cp_001: CP_001_SEED,
    ta_001: TA_001_SEED,
    dr_001: DR_001_SEED,
    lp_001: LP_001_SEED,
    tx_001: TX_001_SEED,
    re_001: RE_001_SEED,
    oc_001: OC_001_SEED
  });

  // STP AUTOMATION: Unblock Filings when Exceptions Clear
  useEffect(() => {
    setFilings(prevFilings => prevFilings.map(filing => {
      const fundExcs = fundState[filing.fund_id] || [];
      const hasBlocking = fundExcs.some(e => e.severity === "error" && e.status === "open");
      if (!hasBlocking && filing.status === "blocked") {
        return { ...filing, status: "ready", notes: "Exceptions cleared. STP Validation Passed." };
      }
      return filing;
    }));
  }, [fundState]);

  // STP AUTOMATION: Inline Editing Clears Exceptions
  const handleUpdateFeedRecord = (feedId: string, recordId: any, field: string, newValue: any) => {
    setMasterFeeds(prev => ({
      ...prev,
      [feedId]: prev[feedId].map(record => {
        if ((record.id && record.id === recordId) || (record.cusip && record.cusip === recordId) || (record.acct && record.acct === recordId)) {
          return { ...record, [field]: newValue };
        }
        return record;
      })
    }));

    if ((field === "cusip" || field === "lei") && newValue) {
      setFundState(prev => {
        const next = { ...prev };
        Object.keys(next).forEach(fid => {
          next[fid] = next[fid].map(e =>
            ((e.title.includes("CUSIP") || e.title.includes("LEI")) && e.status === "open")
              ? { ...e, status: "resolved" as const, resolution: "corrected_source", resolvedBy: "system", thread: [...e.thread, {id:`t${Date.now()}`, userId:"system", text:`Auto-resolved via inline data grid correction.`, ts:"Just now"}]}
              : e
          );
        });
        return next;
      });
      setStreak(s => s + 1);
    }

   // 3. FIXED STP RULE: Holdings Cross-Check (Apple Inc)
    // Strip commas in case the grid passes "284,500" instead of 284500
    const parsedValue = Number(String(newValue).replace(/,/g, ''));
    
    if (field === "shares" && parsedValue === 284500) {
      setFundState(prev => {
        const next = { ...prev };
        Object.keys(next).forEach(fid => {
          next[fid] = next[fid].map(e =>
            // Fix: Target the specific exception ID since "Apple Inc" is in the message, not the title
            (e.code === "HOLDINGS_CROSS_CHECK" && e.status === "open")
              ? { ...e, status: "resolved" as const, resolution: "corrected_source", resolvedBy: "system", thread: [...e.thread, {id:`t${Date.now()}`, userId:"system", text:`Auto-resolved via inline data grid correction. Shares updated to 284,500.`, ts:"Just now"}]}
              : e
          );
        });
        return next;
      });
      setStreak(s => s + 1); 
    }

  };

  const activeFunds = isRealMode ? realFunds : fundSeeds;
  const activeFundState = useMemo(() => (isRealMode ? {} : fundState), [isRealMode, fundState]);
  const activeApprovalState = useMemo(
    () => (isRealMode ? {} : approvalState),
    [isRealMode, approvalState]
  );

  const getStats = useCallback((fund: FundSeed) => {
    const excs = activeFundState[fund.fund_id] || [];
    return {
      total: excs.length,
      resolved: excs.filter(e => e.status === "resolved").length,
      errors: excs.filter(e => e.severity === "error" && e.status === "open").length,
      warnings: excs.filter(e => e.severity === "warning" && e.status === "open").length,
      status: excs.filter(e => e.severity === "error" && e.status === "open").length === 0 ? "READY" : "BLOCKED"
    };
  }, [activeFundState]);

  const blockedFundsList = useMemo(() => activeFunds.filter(f => getStats(f).status === "BLOCKED"), [activeFunds, getStats]);

  const currentUser = useMemo(() => {
    if (realPrincipal) {
      const parts = realPrincipal.full_name.trim().split(/\s+/);
      const initials =
        parts.length >= 2
          ? `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase()
          : realPrincipal.full_name.slice(0, 2).toUpperCase();
      const roleLabel =
        realPrincipal.role.charAt(0).toUpperCase() + realPrincipal.role.slice(1);
      return {
        id: realPrincipal.user_id,
        name: realPrincipal.full_name,
        role: roleLabel,
        initials,
        color: T.actionBase,
        isController: realPrincipal.role === "admin" || realPrincipal.role === "controller",
      };
    }
    return TEAM.find(m=>m.id===currentUserId) || TEAM[0];
  }, [realPrincipal, currentUserId]);

  useEffect(() => {
    const token = getStoredAccessToken();
    if (!token) return;
    apiClient.GET("/api/v1/auth/me").then(({ data }) => {
      if (data) {
        const principal = data as AuthPrincipal;
        setRealPrincipal(principal);
        setView((prev) => (prev === "login" ? "dashboard" : prev));
      } else {
        setStoredAccessToken(null);
      }
    }).catch(() => {
      // API offline — stay on login screen cleanly.
    });
  }, []);

  const [dashSubView, setDashSubView] = useState<string | null>(null);
  const [showGlobalExcs, setShowGlobalExcs] = useState(false);

  const [fxOverrideActive, setFxOverrideActive] = useState(false);

  const [demoKey, setDemoKey] = useState(0);
  const [isDemoRunning, setIsDemoRunning] = useState(false);
  const [demoActiveExcId, setDemoActiveExcId] = useState<string | null>(null);
  const [demoTypingText, setDemoTypingText] = useState("");
  const [demoShouldSubmit, setDemoShouldSubmit] = useState(false);
  const [demoToast, setDemoToast] = useState<string | null>(null);
  const demoRunningRef = useRef(false);

  const handleOpenFund = useCallback((fund: FundSeed, tab?: string, docId?: string) => {
    setSelectedFund(fund);
    setSelectedFundTab(tab ?? null);
    setSelectedFundDocId(docId ?? null);
    setView("fund");
  }, []);

  const handleOpenFundByDbId = useCallback(
    async (fundDbId: string, tab?: string, docId?: string) => {
      let target = realFunds.find((f) => f.dbId === fundDbId) ?? null;
      if (!target) {
        const { data } = await apiClient.GET("/api/v1/funds/{fund_id}", {
          params: { path: { fund_id: fundDbId } },
        });
        if (data) {
          target = mapApiFundToFundSeed(data);
        }
      }
      if (target) {
        handleOpenFund(target, tab, docId);
      } else if (docId) {
        setActiveSidewinderDocId(docId);
        setSelectedFund(null);
        setView("sidewinder");
      }
    },
    [realFunds, handleOpenFund]
  );

  const handleDeleteFund = useCallback(
    async (fund: FundSeed) => {
      if (!fund.dbId) return;
      await apiClient.DELETE("/api/v1/funds/{fund_id}", {
        params: { path: { fund_id: fund.dbId } },
      });
      if (selectedFund?.dbId === fund.dbId) {
        setSelectedFund(null);
      }
      await qc.invalidateQueries({ queryKey: ["funds"] });
      await qc.invalidateQueries({ queryKey: ["sidewinder-docs"] });
    },
    [qc, selectedFund]
  );

  const handleGoToDashboard = (target = "dashboard") => {
    setSelectedFund(null);
    setSelectedFundTab(null);
    setSelectedFundDocId(null);
    if (target === "inbox") {
      setDashSubView("inbox");
      setView("dashboard");
    } else if (target === "dashboard") {
      setDashSubView(null);
      setView("dashboard");
    } else {
      setView(target);
    }
  };
  const handleGoToFilings   = () => { setSelectedFund(null); setView("filings"); };
  const handleGoToEntities  = () => { setSelectedFund(null); setView("entities"); };

  // Dynamic Notification Engine
  const notifications = useMemo(() => {
    const notifs: any[] = [];
    if (!currentUser || isRealMode) return notifs;

    if (currentUser.isController) {
      activeFunds.forEach(f => {
        const approv = activeApprovalState[f.fund_id];
        if (approv?.status === "review_pending") {
          notifs.push({ id: `rev-${f.fund_id}`, type: "review", fund: f, title: "Review Required", message: `${f.name} was submitted for your sign-off.`, time: approv.submittedAt || "Just now", icon: "✓", color: T.okBase, bg: T.okBg });
        }
      });
    }

    Object.entries(activeFundState).forEach(([fid, excs]) => {
      const fund = activeFunds.find(f => f.fund_id === fid);
      if (!fund) return;

      excs.forEach(exc => {
        if (exc.status === "open" && exc.assignee === currentUser.id) {
          notifs.push({ id: `ass-${exc.id}`, type: "assignment", fund, exc, title: "Task Assigned", message: `You were assigned to resolve: ${exc.title}`, time: "Recent", icon: "👤", color: T.actionBase, bg: T.actionBg });
        }

        if (exc.thread.length > 0) {
          const lastMsg = exc.thread[exc.thread.length - 1];
          const iParticipated = exc.thread.some(t => t.userId === currentUser.id);
          if (iParticipated && lastMsg.userId !== currentUser.id) {
            const sender = TEAM.find(m => m.id === lastMsg.userId)?.name || "Someone";
            notifs.push({ id: `msg-${exc.id}`, type: "message", fund, exc, title: "New Reply", message: `${sender}: "${lastMsg.text}"`, time: lastMsg.ts, icon: "💬", color: T.aiBase, bg: T.aiBg });
          }
        }
      });
    });

    return notifs.reverse();
  }, [activeFundState, activeApprovalState, activeFunds, currentUser, isRealMode]);

  const handleLogin = (uid: string, targetView: string) => {
    setRealPrincipal(null);
    setCurrentUserId(uid);
    setView(targetView);
    if (uid === "u1" && targetView === "dashboard") setShowAIToast(true);
  };
  const handleRealLogin = (principal: AuthPrincipal, targetView: string) => {
    setRealPrincipal(principal);
    setCurrentUserId(principal.user_id);
    setView(targetView);
  };
  const handleLogout = () => {
    setStoredAccessToken(null);
    setRealPrincipal(null);
    setCurrentUserId(null);
    setSelectedFund(null);
    setSelectedFundTab(null);
    setSelectedFundDocId(null);
    qc.clear();
    setView("login");
  };
  const handleGoToIngestion = () => { setSelectedFund(null); setView("ingestion"); };

  const handleGoToExceptions = (fundId: string) => {
    const targetFund = activeFunds.find(f => f.fund_id === fundId);
    if (targetFund) { handleOpenFund(targetFund); }
  };

  const handleViewClientExceptions = (clientName: string) => {
    setSelectedFund({
      fund_id: `CLIENT-${clientName}`,
      name: `${clientName} — Consolidated Exceptions`,
      client: clientName,
      series: "All Funds",
      period: "Dec 2024",
      net_assets: 0,
      prior_net_assets: 0,
      sla_days: 0,
      assignedTo: "",
      fundType: "",
      requiredFilings: []
    });
    setView("fund");
  };

  const handleMappingComplete = (feedId: string) => {
    setFeeds(prev => prev.map(f => f.id === feedId ? {...f, status: "success"} : f));
    setMappingSession(null);
  };

  const handleToggleRole = useCallback(()=>setCurrentUserId(prev=>prev==="u4"?"u1":"u4"),[]);

  const getExceptions = (fid: string): Exception[] => {
    if (!fid) return [];
    if (fid.startsWith("CLIENT-")) {
      const clientName = fid.replace("CLIENT-", "");
      const clientFunds = activeFunds.filter(f => f.client === clientName);
      let allExcs: Exception[] = [];
      clientFunds.forEach(f => {
        const excs = activeFundState[f.fund_id] || [];
        const mapped = excs.map(e => ({ ...e, title: `[${f.name}] ${e.title}` }));
        allExcs = [...allExcs, ...mapped];
      });
      return allExcs;
    }
    return activeFundState[fid] || [];
  };

  const getRealFid = (prev: Record<string, Exception[]>, fid: string, excId: string): string => {
    if (fid.startsWith("CLIENT-")) return Object.keys(prev).find(k => prev[k].some(e => e.id === excId)) || fid;
    return fid;
  };

  const handleResolve = useCallback((fid: string, id: string, res: string, ov: string) => {
    setStreak(s=>s+1);
    if(id==='EXC-003' && res==='override_value') setFxOverrideActive(true);
    setFundState(prev=>{
      const realFid = getRealFid(prev, fid, id);
      if(!prev[realFid]) return prev;
      return {...prev,[realFid]:prev[realFid].map(e=>e.id===id?{...e,status:"resolved" as const,resolution:res,overrideValue:ov||"",resolvedBy:currentUserId}:e)}
    });
    if (res === "override_value" || res === "corrected_source") {
      const resolvedFid = getRealFid(fundState, fid, id);
      const exc = (fundState[resolvedFid] || []).find(e => e.id === id);
      if (exc) {
        const newJe = {
          id: `je-exc-${id}-${Date.now()}`,
          date: "2024-12-31",
          ref: `ADJ-${id}`,
          desc: `Auto-adjustment: ${exc.title}${ov ? ` — Override to ${ov}` : ""}`,
          status: "posted",
          mode: "exception_auto",
          lines: [
            { fundId: resolvedFid, acct: exc.account_number || "9999", name: exc.account_name || "", debit: exc.amount || 0, credit: 0 },
            { fundId: resolvedFid, acct: "1000", name: "Clearing / Offset", debit: 0, credit: exc.amount || 0 },
          ],
          createdBy: currentUserId,
          excRef: id,
          currentValue: exc.currentValue,
          expectedValue: exc.expectedValue,
          account_name: exc.account_name,
        };
        // dispatch event for JournalEntriesTab listener
        window.dispatchEvent(new CustomEvent("je-auto-posted", { detail: { fundId: resolvedFid, je: newJe } }));
      }
    }
  },[currentUserId, fundState]);

  const handleReopen=useCallback((fid: string, id: string)=>setFundState(prev=>{
    const realFid = getRealFid(prev, fid, id);
    if(!prev[realFid]) return prev;
    return {...prev,[realFid]:prev[realFid].map(e=>e.id===id?{...e,status:"open" as const,resolution:null,overrideValue:"",resolvedBy:null}:e)}
  }),[]);

  const handleUpdate=useCallback((fid: string, id: string, patch: Partial<Exception>)=>setFundState(prev=>{
    const realFid = getRealFid(prev, fid, id);
    if(!prev[realFid]) return prev;
    return {...prev,[realFid]:prev[realFid].map(e=>e.id===id?{...e,...patch}:e)}
  }),[]);

  const handleGlobalResolve=useCallback((excCode: string, res: string)=>{
    setStreak(s=>s+1);
    setFundState(prev=>{
      const next = {...prev};
      Object.keys(next).forEach(fid => {
        next[fid] = next[fid].map(e => (e.code === excCode && e.status === "open") ? { ...e, status: "resolved" as const, resolution: res, overrideValue: "", resolvedBy: currentUserId } : e);
      });
      return next;
    });
  },[currentUserId]);

  const handleAddThread=useCallback((fid: string, excId: string, text: string, userId?: string)=>{
    const ts=new Date().toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
    const uid=userId||currentUserId;
    setFundState(prev=>{
      const realFid = getRealFid(prev, fid, excId);
      if(!prev[realFid]) return prev;
      return {...prev,[realFid]:prev[realFid].map(e=>e.id===excId?{...e,thread:[...e.thread,{id:`t${Date.now()}`,userId:uid||"system",text,ts}]}:e)}
    });
  },[currentUserId]);

  const handleSubmit=useCallback((fid: string)=>setApprovalState(prev=>({...prev,[fid]:{status:"review_pending" as const,submittedBy:currentUserId,submittedAt:new Date().toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}),approvedBy:null,approvedAt:null}})),[currentUserId]);
  const handleApprove=useCallback((fid: string)=>setApprovalState(prev=>({...prev,[fid]:{...prev[fid],status:"approved" as const,approvedBy:currentUserId,approvedAt:new Date().toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})}})),[currentUserId]);
  const handleBulkSubmitForReview = useCallback((fids: string[]) => {
    setApprovalState(prev => {
      const next = { ...prev };
      fids.forEach(fid => {
        next[fid] = {
          status: "review_pending" as const,
          submittedBy: currentUserId,
          submittedAt: new Date().toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }),
          approvedBy: null,
          approvedAt: null
        };
      });
      return next;
    });
  }, [currentUserId]);
  const handleBulkApprove=useCallback((fids: string[])=>setApprovalState(prev=>{
    const next = {...prev};
    fids.forEach(fid => { next[fid] = {...next[fid], status:"approved" as const, approvedBy:currentUserId, approvedAt:new Date().toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})}; });
    return next;
  }),[currentUserId]);

  const handleReassign=useCallback((fid: string, newUid: string)=>setFundSeeds(prev=>prev.map(f=>f.fund_id===fid?{...f,assignedTo:newUid}:f)),[]);

  const sleep = (ms: number) => new Promise(res => setTimeout(res, ms));
  const handleRunDemo = useCallback(() => {
    if (demoRunningRef.current) {
      demoRunningRef.current = false;
      setIsDemoRunning(false);
      setDemoToast(null);
      return;
    }
    demoRunningRef.current = true;
    setIsDemoRunning(true);
    setDemoKey(k => k + 1);

    const run = async () => {
      await sleep(9600);
      if (!demoRunningRef.current) return;

      const fund = FUNDS_SEED.find(f => f.fund_id === "FND-2024-001");
      setSelectedFund(fund ?? null); setView("fund");
      await sleep(500);
      if (!demoRunningRef.current) return;

      setDemoActiveExcId("EXC-H01");
      await sleep(1000);
      if (!demoRunningRef.current) return;

      const comment = "Reviewing T+1 settlement lag on AAPL position.";
      for (let i = 0; i <= comment.length; i++) {
        if (!demoRunningRef.current) return;
        setDemoTypingText(comment.slice(0, i));
        await sleep(45);
      }
      await sleep(500);
      if (!demoRunningRef.current) return;

      setDemoShouldSubmit(true);
      await sleep(200);
      setDemoShouldSubmit(false);
      setDemoTypingText("");

      await sleep(2200);
      if (!demoRunningRef.current) return;
      handleResolve("FND-2024-001", "EXC-H01", "accept_as_is", "");

      await sleep(600);
      if (!demoRunningRef.current) return;
      setSelectedFund(null); setView("dashboard");
      setDemoActiveExcId(null);

      await sleep(600);
      if (!demoRunningRef.current) return;
      setDemoToast("✓ Touchless Demo Complete — 4 auto-resolved, 1 human-assisted");
      setTimeout(() => setDemoToast(null), 6000);

      demoRunningRef.current = false;
      setIsDemoRunning(false);
    };
    run();
  }, [handleResolve]);

  if (view === "login") return <><StyleInjector/><LoginScreen onLogin={handleLogin} onRealLogin={handleRealLogin} /></>;
  if (view === "auditor_portal") return <><StyleInjector/><AuditorPortal onClose={handleLogout} /></>;

  if (mappingSession) {
    return (
      <>
        <StyleInjector/>
        <AiDataMappingScreen session={mappingSession} onBack={()=>setMappingSession(null)} onComplete={handleMappingComplete} />
      </>
    );
  }

  const currentView=selectedFund?"fund":view;

  return (
    <div style={{...SANS,background:T.appBg,minHeight:"100vh",color:T.textPrimary,fontSize:13}}>
      <StyleInjector/>
      {showAIToast && <AILearningToast onClose={() => setShowAIToast(false)} />}
      {showAiSettings && <AiParameterTuning onClose={() => setShowAiSettings(false)} />}
      <GlobalHeader
        view={currentView}
        fund={selectedFund}
        currentUser={currentUser}
        onToggleRole={handleToggleRole}
        onLogout={handleLogout}
        onGoToIngestion={handleGoToIngestion}
        onGoToFilings={handleGoToFilings}
        onGoToEntities={handleGoToEntities}
        onOpenAiSettings={()=>setShowAiSettings(true)}
        onGoToDashboard={handleGoToDashboard}
        streak={streak}
        notificationCount={notifications.length}
        fundState={activeFundState}
        fundSeeds={activeFunds}
      />
      {view==="onboarding"&&!selectedFund&&(
        <SecOnboardingView
          onOpenSidewinder={(docId)=>{ setActiveSidewinderDocId(docId); setView("sidewinder"); }}
          onBackToDashboard={()=>handleGoToDashboard("dashboard")}
          onOpenFundWorkspace={(fundDbId, tab, docId)=>handleOpenFundByDbId(fundDbId, tab, docId)}
        />
      )}
      {view==="sidewinder"&&!selectedFund&&<SidewinderWorkspace initialDocumentId={activeSidewinderDocId} onGoToOnboarding={()=>setView("onboarding")} />}
      {view==="ingestion"&&!selectedFund&&(
        <IngestionStatusWidget
          feeds={feeds}
          setFeeds={setFeeds}
          currentUser={currentUser}
          isRealMode={isRealMode}
          onOpenFundWorkspace={(fundDbId: string, tab?: string)=>handleOpenFundByDbId(fundDbId, tab)}
          onOpenOnboarding={()=>setView("onboarding")}
          onGoToDashboard={()=>{setView("dashboard");}}
          onOpenMapping={session=>setMappingSession(session)}
          onGoToExceptions={handleGoToExceptions}
          setView={setView}
        />
      )}
      {view === "schemas" && <SchemaRegistryView onBack={() => setView("ingestion")} onOpenStudio={(id) => { setActiveSchema(id); setView("schema_studio"); }} />}
      {view === "schema_studio" && <SchemaStudioView schemaId={activeSchema} onBack={() => setView("schemas")} />}
      {view==="filings"&&!selectedFund&&<BeverleyFilingTracker filings={filings} setFilings={setFilings} onGoToDashboard={()=>{setView("dashboard");}} />}
      {view==="audit_logs"&&!selectedFund&&<GlobalAuditLogView onBack={()=>setView("dashboard")} />}
      {view==="entities"&&!selectedFund&&(
        <GlobalEntityManager
          fundSeeds={activeFunds}
          isRealMode={isRealMode}
          onOpenOnboarding={()=>setView("onboarding")}
          onSelectFund={(f, tab, docId)=>handleOpenFund(f, tab, docId)}
          onDeleteFund={isRealMode ? handleDeleteFund : undefined}
        />
      )}
      {view==="data_architecture"&&!selectedFund&&<IntegrationsAndArchitectureHub fundSeeds={activeFunds} masterFeeds={masterFeeds} onBack={()=>setView("dashboard")} />}
      {view==="data_exchange"&&!selectedFund&&<DataExchangeView onBack={()=>setView("dashboard")} />}
      {demoToast && <div className="slide-in" style={{position:"fixed",top:70,right:24,background:T.navyHeader,border:`1px solid ${T.okBase}`,color:"#fff",padding:"14px 20px",borderRadius:8,boxShadow:"0 10px 25px rgba(0,0,0,0.2)",zIndex:9999,display:"flex",gap:12,alignItems:"center",...SANS,fontSize:13,fontWeight:600}}><span style={{fontSize:18}}>✓</span>{demoToast}<button onClick={()=>setDemoToast(null)} style={{background:"none",border:"none",color:"#94a3b8",cursor:"pointer",fontSize:16,marginLeft:8}}>✕</button></div>}
      {view==="dashboard"&&!selectedFund&&(
        <Dashboard
          isRealMode={isRealMode}
          fundsLoading={realFundsLoading}
          onOpenOnboarding={isRealMode ? ()=>{ setSelectedFund(null); setView("onboarding"); } : undefined}
          onBulkSubmitForReview={handleBulkSubmitForReview}
          dashSubView={dashSubView}
          fundState={activeFundState}
          fundSeeds={activeFunds}
          approvalState={activeApprovalState}
          currentUser={currentUser}
          notifications={notifications}
          onSelectFund={(f: FundSeed)=>handleOpenFund(f)}
          onReassign={handleReassign}
          onViewClientExceptions={handleViewClientExceptions}
          onBulkApprove={handleBulkApprove}
          onGlobalResolve={handleGlobalResolve}
          onGoToAudit={()=>setView("audit_logs")}
          onRunDemo={handleRunDemo}
          isDemoRunning={isDemoRunning}
          demoKey={demoKey}
          showGlobalExcs={showGlobalExcs}
          setShowGlobalExcs={setShowGlobalExcs}
          onSingleResolve={(fid: string, excId: string, res: string, ov?: string)=>handleResolve(fid,excId,res,ov||"")}
          onSelectFundFromGlobal={(fund: FundSeed)=>handleOpenFund(fund)}
        />
      )}
      {selectedFund&&(
        <FundView
          key={selectedFund.fund_id}
          fund={selectedFund}
          fundSeeds={activeFunds}
          initialTab={selectedFundTab}
          initialDocumentId={selectedFundDocId}
          onOpenOnboarding={()=>{ setSelectedFund(null); setView("onboarding"); }}
          onSelectFund={(f: FundSeed)=>handleOpenFund(f)}
          exceptions={getExceptions(selectedFund.fund_id)}
          approval={activeApprovalState[selectedFund.fund_id] || {status:"open"}}
          currentUser={currentUser}
          masterFeeds={masterFeeds}
          blockedFunds={blockedFundsList}
          onUpdateFeedRecord={handleUpdateFeedRecord}
          onResolve={(id: string, res: string, ov: string)=>handleResolve(selectedFund.fund_id,id,res,ov)}
          onReopen={(id: string)=>handleReopen(selectedFund.fund_id,id)}
          onUpdate={(id: string, patch: Partial<Exception>)=>handleUpdate(selectedFund.fund_id,id,patch)}
          onAddThread={(excId: string, txt: string, uid?: string)=>handleAddThread(selectedFund.fund_id,excId,txt,uid)}
          onSubmit={()=>handleSubmit(selectedFund.fund_id)}
          onApprove={()=>handleApprove(selectedFund.fund_id)}
          onBack={()=>{ setSelectedFund(null); setSelectedFundTab(null); setSelectedFundDocId(null); setDashSubView("client"); setView("dashboard"); }}
          onRequireRelogin={handleLogout}
          demoActiveExcId={demoActiveExcId}
          demoTypingText={demoTypingText}
          demoShouldSubmit={demoShouldSubmit}
          fxOverrideActive={fxOverrideActive}
          returnToGlobal={showGlobalExcs ? ()=>{ setSelectedFund(null); setView("dashboard"); } : null}
        />
      )}
    </div>
  );
}
