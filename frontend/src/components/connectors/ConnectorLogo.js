import React from 'react';
import { DataCloudIcon, PostgreSQLLogo, SnowflakeLogo, CustomMartLogo } from '../DataCloudIcons';

// Neutral lettermark tiles for connectors without a vector mark in the app.
const Monogram = ({ text, color, size }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
    <rect width="24" height="24" rx="6" fill={color} fillOpacity="0.12" />
    <text
      x="12"
      y="12"
      dy="0.35em"
      textAnchor="middle"
      fontSize={text.length > 2 ? 7.5 : 9.5}
      fontWeight="800"
      fill={color}
      fontFamily="Urbanist, sans-serif"
    >
      {text}
    </text>
  </svg>
);

const SpreadsheetMark = ({ size }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <rect width="24" height="24" rx="6" fill="#16A34A" fillOpacity="0.12" />
    <rect x="6" y="5" width="12" height="14" rx="2" stroke="#16A34A" strokeWidth="1.6" />
    <path d="M6 9.5h12M6 14h12M11 9.5V19" stroke="#16A34A" strokeWidth="1.4" />
  </svg>
);

const LOGOS = {
  postgres: (size) => <PostgreSQLLogo size={size} />,
  mysql: (size) => <Monogram text="My" color="#00758F" size={size} />,
  quickbooks: (size) => <Monogram text="qb" color="#2CA01C" size={size} />,
  file: (size) => <SpreadsheetMark size={size} />,
  sample: (size) => <DataCloudIcon size={size} />,
  snowflake: (size) => <SnowflakeLogo size={size} />,
  xero: (size) => <Monogram text="X" color="#13B5EA" size={size} />,
  netsuite: (size) => <Monogram text="NS" color="#1A4F7A" size={size} />,
  sage_intacct: (size) => <Monogram text="SI" color="#00A651" size={size} />,
  business_central: (size) => <Monogram text="BC" color="#0B6A62" size={size} />,
  sap_business_one: (size) => <Monogram text="B1" color="#0070F2" size={size} />,
  sap_s4hana: (size) => <Monogram text="S4" color="#0A3B85" size={size} />,
};

export default function ConnectorLogo({ connectorId, size = 24 }) {
  const render = LOGOS[connectorId];
  return render ? render(size) : <CustomMartLogo size={size} />;
}
