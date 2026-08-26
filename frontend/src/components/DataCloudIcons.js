import React from 'react';

/**
 * High-fidelity, vibrant Data Cloud & Cloud Warehouse vector icons
 */

export const DataCloudIcon = ({ className = "w-5 h-5", size = 20 }) => (
  <svg 
    width={size} 
    height={size} 
    viewBox="0 0 32 32" 
    fill="none" 
    xmlns="http://www.w3.org/2000/svg"
    className={className}
  >
    <defs>
      <linearGradient id="cloudGrad" x1="4" y1="4" x2="28" y2="28" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#38BDF8" />
        <stop offset="50%" stopColor="#2563EB" />
        <stop offset="100%" stopColor="#1D4ED8" />
      </linearGradient>
      <linearGradient id="diskGrad" x1="10" y1="16" x2="22" y2="26" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stopColor="#67E8F9" />
        <stop offset="100%" stopColor="#3B82F6" />
      </linearGradient>
      <filter id="cloudGlow" x="-20%" y="-20%" width="140%" height="140%">
        <feDropShadow dx="0" dy="1" stdDeviation="1.5" floodColor="#2563EB" floodOpacity="0.3" />
      </filter>
    </defs>
    
    {/* Cloud Body with subtle elevation shadow */}
    <path 
      d="M9.5 24C6.46 24 4 21.54 4 18.5C4 15.65 6.16 13.31 8.95 13.04C9.8 8.98 13.38 6 17.65 6C22.25 6 26.02 9.47 26.44 14.03C27.91 14.83 29 16.39 29 18.2C29 20.85 26.85 23 24.2 23L23 23" 
      stroke="url(#cloudGrad)" 
      strokeWidth="2.2" 
      strokeLinecap="round" 
      strokeLinejoin="round"
      filter="url(#cloudGlow)"
    />

    {/* Integrated Central Data Cylinder / Stack */}
    <ellipse cx="16" cy="15.5" rx="5" ry="1.8" fill="url(#diskGrad)" />
    <path 
      d="M11 15.5V19C11 19.99 13.24 20.8 16 20.8C18.76 20.8 21 19.99 21 19V15.5" 
      stroke="#38BDF8" 
      strokeWidth="1.6" 
      strokeLinecap="round" 
    />
    <path 
      d="M11 19V22.5C11 23.49 13.24 24.3 16 24.3C18.76 24.3 21 23.49 21 22.5V19" 
      stroke="#2563EB" 
      strokeWidth="1.6" 
      strokeLinecap="round" 
    />

    {/* Floating Data Packet Nodes */}
    <circle cx="24.5" cy="10.5" r="1.5" fill="#38BDF8" />
    <circle cx="8" cy="19.5" r="1.2" fill="#60A5FA" />
  </svg>
);

export const SnowflakeLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <path d="M12 2V22M12 2L10 4.5M12 2L14 4.5M12 22L10 19.5M12 22L14 19.5" stroke="#29B5E8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M3.34 7L20.66 17M3.34 7L5.84 6.5M3.34 7L4.5 9.5M20.66 17L18.16 17.5M20.66 17L19.5 14.5" stroke="#29B5E8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <path d="M3.34 17L20.66 7M3.34 17L4.5 14.5M3.34 17L5.84 17.5M20.66 7L19.5 9.5M20.66 7L18.16 6.5" stroke="#29B5E8" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    <circle cx="12" cy="12" r="2.5" fill="#29B5E8" />
  </svg>
);

export const BigQueryLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect x="3" y="4" width="13" height="13" rx="2.5" fill="#4285F4" fillOpacity="0.15" stroke="#4285F4" strokeWidth="1.8" />
    <path d="M3 9H16M3 13H16M8 4V17M12 4V17" stroke="#4285F4" strokeWidth="1.2" strokeOpacity="0.6" />
    {/* BigQuery Magnifying Glass Overlay with Google Colors */}
    <circle cx="15.5" cy="14.5" r="4.5" fill="white" stroke="#EA4335" strokeWidth="2" />
    <circle cx="15.5" cy="14.5" r="2" fill="#FBBC04" />
    <path d="M19 18L22 21" stroke="#34A853" strokeWidth="2.5" strokeLinecap="round" />
  </svg>
);

export const PostgreSQLLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#336791" fillOpacity="0.12" />
    <path d="M12 4C7.58 4 4 7.58 4 12C4 15.54 6.3 18.55 9.5 19.6V17.2C8.6 16.8 8 15.9 8 14.8C8 13.5 9 12.5 10.3 12.5C10.7 12.5 11 12.6 11.3 12.8V7.5C11.3 6.7 12 6 12.8 6C13.6 6 14.3 6.7 14.3 7.5V11C14.7 10.7 15.2 10.5 15.8 10.5C17.5 10.5 18.8 11.8 18.8 13.5C18.8 14.6 18.2 15.5 17.3 16V19.8C19.8 18.6 21.5 16 21.5 12C21.5 7.58 17.92 4 13.5 4H12Z" fill="#336791" />
    <circle cx="10.5" cy="9.5" r="1" fill="#FFFFFF" />
  </svg>
);

export const DatabricksLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#FF3621" fillOpacity="0.1" />
    <path d="M12 3L3.5 7.8L12 12.6L20.5 7.8L12 3Z" fill="#FF3621" />
    <path d="M3.5 11.2L12 16L20.5 11.2L18 9.8L12 13.2L6 9.8L3.5 11.2Z" fill="#FF3621" fillOpacity="0.8" />
    <path d="M3.5 14.6L12 19.4L20.5 14.6L18 13.2L12 16.6L6 13.2L3.5 14.6Z" fill="#FF3621" fillOpacity="0.6" />
  </svg>
);

export const RedshiftLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#8C4FFF" fillOpacity="0.1" />
    <path d="M12 4L19 8V16L12 20L5 16V8L12 4Z" stroke="#8C4FFF" strokeWidth="1.8" strokeLinejoin="round" />
    <path d="M12 4V12M12 12V20M12 12L19 8M12 12L5 8" stroke="#8C4FFF" strokeWidth="1.8" strokeLinejoin="round" />
    <circle cx="12" cy="12" r="2.5" fill="#E7157B" />
  </svg>
);

export const CustomMartLogo = ({ className = "w-6 h-6", size = 24 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" className={className}>
    <rect width="24" height="24" rx="6" fill="#4F46E5" fillOpacity="0.1" />
    <rect x="5" y="5" width="6" height="6" rx="1.5" fill="#6366F1" />
    <rect x="13" y="5" width="6" height="6" rx="1.5" fill="#818CF8" />
    <rect x="5" y="13" width="6" height="6" rx="1.5" fill="#818CF8" />
    <rect x="13" y="13" width="6" height="6" rx="1.5" fill="#4F46E5" />
    <circle cx="12" cy="12" r="1.5" fill="#FFFFFF" />
  </svg>
);

/**
 * Connector Logo Resolver Helper
 */
export const getConnectorLogo = (type, size = 24) => {
  switch (type) {
    case 'Snowflake':
      return <SnowflakeLogo size={size} />;
    case 'Google BigQuery':
      return <BigQueryLogo size={size} />;
    case 'PostgreSQL':
      return <PostgreSQLLogo size={size} />;
    case 'Databricks':
      return <DatabricksLogo size={size} />;
    case 'AWS Redshift':
      return <RedshiftLogo size={size} />;
    default:
      return <CustomMartLogo size={size} />;
  }
};
