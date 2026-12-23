import React, { useState, useEffect } from 'react';
import { T, SANS, MONO } from '../../theme/tokens';
import { FieldLabel } from '../primitives/Card';
import { apiClient, setStoredAccessToken } from '../../lib/api';

export interface AuthPrincipal {
  user_id: string;
  tenant_id: string;
  email: string;
  full_name: string;
  role: 'admin' | 'controller' | 'preparer' | 'auditor' | 'client';
}

export function LoginScreen({
  onLogin,
  onRealLogin,
}: {
  onLogin: (uid: string, targetView: string) => void;
  onRealLogin: (principal: AuthPrincipal, targetView: string) => void;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [step, setStep] = useState<"login" | "mfa">("login");
  const [mfaCode, setMfaCode] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [valuePropIdx, setValuePropIdx] = useState(0);

  const valueProps = [
    "High-velocity financial reporting.",
    "Automated SEC fund onboarding.",
    "Real-page publishing with Sidewinder.",
  ];

  useEffect(() => {
    const interval = setInterval(() => {
      setValuePropIdx((prev) => (prev + 1) % valueProps.length);
    }, 4000);
    return () => clearInterval(interval);
  }, []);

  const canSubmit = email.trim().includes("@") && password.length > 0 && !submitting;

  const submitCredentials = async (totpCode?: string) => {
    setError("");
    setSubmitting(true);
    try {
      const { data, error: apiErr, response } = await apiClient.POST("/api/v1/auth/login", {
        body: {
          email: email.trim(),
          password,
          totp_code: totpCode ?? null,
        },
      });
      if (apiErr || !data) {
        const detail =
          typeof apiErr === "object" && apiErr && "detail" in apiErr
            ? String((apiErr as any).detail)
            : response?.status === 401
              ? "Invalid email or password."
              : response?.status === 403
                ? "Access denied for this account. Contact your workspace administrator."
                : "Unable to sign in. Ensure the Torrance API is running.";
        if (detail.toLowerCase().includes("mfa")) {
          setStep("mfa");
          setError(totpCode ? detail : "");
        } else {
          setError(detail);
        }
        return;
      }

      setStoredAccessToken(data.access_token);
      const principal = data.principal as AuthPrincipal;
      const targetView = principal.role === "auditor" ? "auditor_portal" : "dashboard";
      onRealLogin(principal, targetView);
    } catch {
      setError("Cannot reach Torrance API (/api/v1/auth/login). Start the API or use Offline Prototype Mode.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div style={{ display: "flex", height: "100vh", fontFamily: SANS.fontFamily, overflow: "hidden" }}>
      <div
        style={{
          flex: 1,
          background: T.navyHeader,
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          padding: "0 10%",
          position: "relative",
        }}
      >
        <div
          style={{
            position: "absolute",
            inset: 0,
            opacity: 0.03,
            backgroundImage: "radial-gradient(circle at 2px 2px, #ffffff 1px, transparent 0)",
            backgroundSize: "32px 32px",
          }}
        />
        <div style={{ zIndex: 1 }}>
          <div style={{ fontSize: 28, fontWeight: 700, color: "#fff", letterSpacing: "0.04em", marginBottom: 24 }}>
            <span style={{ color: T.actionBase }}>T</span>ORRANCE
          </div>
          <div key={valuePropIdx} className="fade-in" style={{ fontSize: 38, fontWeight: 300, color: "#e2e6ed", lineHeight: 1.3, maxWidth: 480 }}>
            {valueProps[valuePropIdx]}
          </div>
          <div style={{ fontSize: 16, color: T.textMuted, marginTop: 16 }}>
            Fever House · Compute once, reuse everywhere.
          </div>
        </div>
      </div>

      <div style={{ flex: 1, background: T.cardBg, display: "flex", alignItems: "center", justifyContent: "center" }}>
        <div style={{ width: "100%", maxWidth: 400, padding: "0 32px" }}>
          {step === "login" ? (
            <div className="fade-in">
              <h2 style={{ fontSize: 24, fontWeight: 700, color: T.textPrimary, marginBottom: 8 }}>
                Sign in to Torrance
              </h2>
              <p style={{ fontSize: 12, color: T.textMuted, marginBottom: 24 }}>
                Authenticate against the Torrance Platform API.
              </p>

              {error && (
                <div
                  style={{
                    background: T.errorBg,
                    border: `1px solid ${T.errorBorder}`,
                    color: T.errorBase,
                    padding: "10px 14px",
                    borderRadius: 6,
                    fontSize: 12,
                    marginBottom: 18,
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                  }}
                >
                  <span style={{ fontWeight: 700 }}>✕</span>
                  {error}
                </div>
              )}

              <div style={{ marginBottom: 16 }}>
                <FieldLabel>Email Address</FieldLabel>
                <input
                  type="email"
                  autoFocus
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="name@firm.com"
                  style={{
                    width: "100%",
                    padding: "10px 14px",
                    borderRadius: 6,
                    border: `1px solid ${error ? T.errorBorder : T.border}`,
                    fontSize: 13,
                    fontFamily: SANS.fontFamily,
                  }}
                  onKeyDown={(e) => e.key === "Enter" && canSubmit && submitCredentials()}
                />
              </div>

              <div style={{ marginBottom: 22 }}>
                <FieldLabel>Password</FieldLabel>
                <div style={{ position: "relative" }}>
                  <input
                    type={showPassword ? "text" : "password"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    style={{
                      width: "100%",
                      padding: "10px 38px 10px 14px",
                      borderRadius: 6,
                      border: `1px solid ${error ? T.errorBorder : T.border}`,
                      fontSize: 13,
                      fontFamily: SANS.fontFamily,
                    }}
                    onKeyDown={(e) => e.key === "Enter" && canSubmit && submitCredentials()}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    style={{
                      position: "absolute",
                      right: 10,
                      top: "50%",
                      transform: "translateY(-50%)",
                      background: "none",
                      border: "none",
                      color: T.textMuted,
                      cursor: "pointer",
                      fontSize: 16,
                    }}
                  >
                    {showPassword ? "👁" : "👁‍🗨"}
                  </button>
                </div>
              </div>

              <button
                disabled={!canSubmit}
                onClick={() => submitCredentials()}
                style={{
                  width: "100%",
                  padding: "12px",
                  borderRadius: 6,
                  border: "none",
                  background: canSubmit ? T.actionBase : T.border,
                  color: canSubmit ? "#fff" : T.textMuted,
                  fontSize: 13,
                  fontWeight: 700,
                  cursor: canSubmit ? "pointer" : "not-allowed",
                }}
              >
                {submitting ? "Signing in..." : "Sign In"}
              </button>

              <div style={{ display: "flex", alignItems: "center", gap: 12, margin: "22px 0 14px" }}>
                <div style={{ flex: 1, height: 1, background: "#eef1f5" }} />
                <div style={{ fontSize: 10, color: T.textMuted, textTransform: "uppercase" }}>
                  Prototype Fallback
                </div>
                <div style={{ flex: 1, height: 1, background: "#eef1f5" }} />
              </div>

              <button
                type="button"
                onClick={() => onLogin("u4", "dashboard")}
                style={{
                  width: "100%",
                  padding: "9px",
                  borderRadius: 6,
                  border: `1px solid ${T.border}`,
                  background: T.appBg,
                  color: T.textMuted,
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Open Offline Prototype Mode (Mock Data)
              </button>
            </div>
          ) : (
            <div className="slide-in" style={{ textAlign: "center" }}>
              <div style={{ fontSize: 32, marginBottom: 16 }}>🔒</div>
              <h2 style={{ fontSize: 20, fontWeight: 700, color: T.textPrimary, marginBottom: 8 }}>
                Two-Factor Authentication
              </h2>
              <p style={{ fontSize: 13, color: T.textMuted, marginBottom: 24, lineHeight: 1.5 }}>
                Enter the 6-digit TOTP code from your authenticator app.
              </p>

              {error && (
                <div
                  style={{
                    background: T.errorBg,
                    border: `1px solid ${T.errorBorder}`,
                    color: T.errorBase,
                    padding: "10px 14px",
                    borderRadius: 6,
                    fontSize: 12,
                    marginBottom: 18,
                  }}
                >
                  ✕ {error}
                </div>
              )}

              <input
                type="text"
                autoFocus
                maxLength={6}
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value.replace(/\D/g, ""))}
                placeholder="000000"
                style={{
                  ...MONO,
                  width: "100%",
                  padding: "14px",
                  borderRadius: 8,
                  border: `1px solid ${error ? T.errorBorder : T.border}`,
                  fontSize: 24,
                  textAlign: "center",
                  letterSpacing: "0.3em",
                  marginBottom: 24,
                }}
                onKeyDown={(e) => e.key === "Enter" && mfaCode.length === 6 && submitCredentials(mfaCode)}
              />

              <button
                disabled={mfaCode.length !== 6 || submitting}
                onClick={() => submitCredentials(mfaCode)}
                style={{
                  width: "100%",
                  padding: "12px",
                  borderRadius: 6,
                  border: "none",
                  background: mfaCode.length === 6 ? T.actionBase : T.border,
                  color: mfaCode.length === 6 ? "#fff" : T.textMuted,
                  fontSize: 13,
                  fontWeight: 700,
                  cursor: mfaCode.length === 6 ? "pointer" : "not-allowed",
                }}
              >
                {submitting ? "Verifying..." : "Verify Code"}
              </button>

              <button
                onClick={() => {
                  setStep("login");
                  setMfaCode("");
                  setError("");
                }}
                style={{
                  marginTop: 16,
                  background: "none",
                  border: "none",
                  color: T.textMuted,
                  fontSize: 12,
                  cursor: "pointer",
                }}
              >
                ← Back to login
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
