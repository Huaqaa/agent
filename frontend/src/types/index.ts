export interface Message {
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  metadata?: {
    interaction_id?: string;
    chart_image_base64?: string;
    sql_generated?: string;
    table_data?: {
      data: any[];
      row_count: number;
    };
    duration?: number;
    error?: boolean;
  };
}

export interface FileData {
  name: string;
  size: number;
  type: string;
  content?: string | ArrayBuffer | null;
}

export type AppMode = 'info' | 'chat' | 'da' | 'db' | 'erp';