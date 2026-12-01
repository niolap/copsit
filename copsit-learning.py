#!/usr/bin/env python3
"""
Copsit Learning Tool - Processes Oracle documentation PDFs into embeddings

Usage:
    python copsit-learning.py --learn /path/to/oracle/pdfs
    python copsit-learning.py --learn /path/to/oracle/pdfs --output ~/.copsit/embeddings/
"""

import argparse
import sys
import json
import re
from pathlib import Path
from datetime import datetime
import pymupdf
import chromadb
from sentence_transformers import SentenceTransformer


class CopsitLearningTool:
    def __init__(self, output_dir=None):
        self.output_dir = Path(output_dir) if output_dir else Path.home() / ".copsit"
        self.doc_dir = self.output_dir / "doc"
        self.embeddings_dir = self.output_dir / "embeddings"
        self.embedding_model = None
        self.chroma_client = None
        
        # Ensure directories exist
        self._ensure_dirs()
    
    def _ensure_dirs(self):
        """Create necessary directories"""
        self.output_dir.mkdir(exist_ok=True)
        self.doc_dir.mkdir(exist_ok=True)
        self.embeddings_dir.mkdir(exist_ok=True)
        print(f"✅ Output directories created: {self.output_dir}")
    
    def _init_embedding_model(self):
        """Initialize the embedding model"""
        if self.embedding_model is None:
            print("Loading embedding model (Sentence-BERT)...")
            self.embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
            print("✅ Embedding model loaded")
    
    def _init_chroma_client(self):
        """Initialize Chroma client"""
        if self.chroma_client is None:
            self.chroma_client = chromadb.PersistentClient(path=str(self.embeddings_dir))
            print("✅ Chroma client initialized")
    
    def _preprocess_text(self, text):
        """Clean and preprocess text content"""
        text = re.sub(r'\s+', ' ', text)
        text = text.strip()
        return text
    
    def _chunk_text(self, text, chunk_size=500, overlap=50):
        """Split text into overlapping chunks for better RAG performance"""
        words = text.split()
        chunks = []
        
        for i in range(0, len(words), chunk_size - overlap):
            chunk = ' '.join(words[i:i + chunk_size])
            if chunk.strip():
                chunks.append(chunk.strip())
            
            if i + chunk_size >= len(words):
                break
        
        return chunks
    
    def _find_pdfs_recursively(self, path):
        """Find all PDF files in the path recursively"""
        search_path = Path(path)
        
        if not search_path.exists():
            raise FileNotFoundError(f"Path does not exist: {path}")
        
        pdf_files = []
        if search_path.is_file() and search_path.suffix.lower() == '.pdf':
            pdf_files.append(search_path)
        elif search_path.is_dir():
            pdf_files.extend(search_path.rglob("*.pdf"))
        
        return sorted(pdf_files)
    
    def _extract_pdf_text(self, pdf_path):
        """Extract text content from PDF file"""
        try:
            doc = pymupdf.open(pdf_path)
            text_content = []
            
            for page_num in range(doc.page_count):
                page = doc[page_num]
                text = page.get_text()
                if text.strip():
                    text_content.append({
                        'page': page_num + 1,
                        'text': text.strip()
                    })
            
            doc.close()
            return text_content
            
        except Exception as e:
            print(f"❌ Error extracting text from {pdf_path.name}: {e}")
            return None
    
    def _save_extracted_text(self, pdf_path, text_content):
        """Save extracted text to JSON file"""
        relative_path = pdf_path.relative_to(pdf_path.parent.parent if pdf_path.parent.parent.exists() else pdf_path.parent)
        output_file = self.doc_dir / f"{relative_path.stem}.json"
        output_file.parent.mkdir(parents=True, exist_ok=True)
        
        doc_data = {
            'source_pdf': str(pdf_path),
            'extracted_at': datetime.now().isoformat(),
            'pages': text_content
        }
        
        with output_file.open('w', encoding='utf-8') as f:
            json.dump(doc_data, f, indent=2, ensure_ascii=False)
        
        return output_file
    
    def _create_embeddings_collection(self):
        """Create or get the embeddings collection"""
        self._init_chroma_client()
        try:
            collection = self.chroma_client.get_collection("oracle_docs")
            # Clear existing collection for fresh learning
            print("🔄 Clearing existing embeddings collection...")
            self.chroma_client.delete_collection("oracle_docs")
        except:
            pass
        
        collection = self.chroma_client.create_collection("oracle_docs")
        return collection
    
    def _process_text_for_rag(self, text_content, pdf_path, collection):
        """Process PDF content and add to embeddings collection"""
        self._init_embedding_model()
        
        documents = []
        metadatas = []
        ids = []
        
        for page_info in text_content:
            page_text = self._preprocess_text(page_info['text'])
            chunks = self._chunk_text(page_text)
            
            for chunk_idx, chunk in enumerate(chunks):
                doc_id = f"{pdf_path.stem}_p{page_info['page']}_c{chunk_idx}"
                
                documents.append(chunk)
                metadatas.append({
                    'source_pdf': str(pdf_path),
                    'page': page_info['page'],
                    'chunk_index': chunk_idx,
                    'total_chunks': len(chunks),
                    'pdf_name': pdf_path.name
                })
                ids.append(doc_id)
        
        if documents:
            print(f"  → Creating embeddings for {len(documents)} chunks")
            embeddings = self.embedding_model.encode(documents)
            
            collection.add(
                embeddings=embeddings.tolist(),
                documents=documents,
                metadatas=metadatas,
                ids=ids
            )
            
            return len(documents)
        
        return 0
    
    def learn_from_path(self, path):
        """Main learning function - process PDFs and create embeddings"""
        print(f"\n📚 Learning from Oracle PDFs at: {path}")
        
        try:
            # Find all PDFs
            pdf_files = self._find_pdfs_recursively(path)
            
            if not pdf_files:
                print(f"❌ No PDF files found in: {path}")
                return False
            
            print(f"Found {len(pdf_files)} PDF files to process")
            
            # Create embeddings collection
            collection = self._create_embeddings_collection()
            
            # Process each PDF
            processed_count = 0
            total_chunks = 0
            
            for pdf_file in pdf_files:
                print(f"\n📄 Processing: {pdf_file.name}")
                text_content = self._extract_pdf_text(pdf_file)
                
                if text_content:
                    # Save extracted text
                    output_file = self._save_extracted_text(pdf_file, text_content)
                    print(f"  → Extracted {len(text_content)} pages to {output_file.name}")
                    
                    # Create embeddings
                    chunk_count = self._process_text_for_rag(text_content, pdf_file, collection)
                    total_chunks += chunk_count
                    processed_count += 1
                    print(f"  ✅ Created {chunk_count} embedding chunks")
                else:
                    print(f"  ❌ Failed to extract text from {pdf_file.name}")
            
            # Summary
            print(f"\n" + "="*60)
            print("🎉 LEARNING COMPLETE!")
            print("="*60)
            print(f"📄 PDFs processed: {processed_count}/{len(pdf_files)}")
            print(f"📝 Text files: {self.doc_dir}")
            print(f"🧠 Embeddings: {total_chunks} chunks in {self.embeddings_dir}")
            print(f"💾 Database size: {self._get_db_size():.1f} MB")
            print("="*60)
            
            return total_chunks > 0
            
        except Exception as e:
            print(f"❌ Learning failed: {e}")
            return False
    
    def _get_db_size(self):
        """Calculate database size in MB"""
        total_size = 0
        try:
            for file_path in self.embeddings_dir.rglob("*"):
                if file_path.is_file():
                    total_size += file_path.stat().st_size
        except:
            return 0
        return total_size / (1024 * 1024)
    
    def verify_embeddings(self):
        """Verify that embeddings were created successfully"""
        try:
            self._init_chroma_client()
            collection = self.chroma_client.get_collection("oracle_docs")
            count = collection.count()
            print(f"✅ Embeddings verified: {count} documents in collection")
            
            # Test query
            test_results = collection.query(
                query_texts=["Oracle database"],
                n_results=3
            )
            
            if test_results['documents'] and test_results['documents'][0]:
                print(f"✅ RAG test successful: Found {len(test_results['documents'][0])} relevant documents")
                return True
            else:
                print("⚠️  RAG test failed: No documents found")
                return False
                
        except Exception as e:
            print(f"❌ Verification failed: {e}")
            return False


def main():
    parser = argparse.ArgumentParser(
        description="Copsit Learning Tool - Process Oracle documentation PDFs into embeddings"
    )
    parser.add_argument(
        '--learn',
        required=True,
        help='Path to Oracle PDF documentation (will be processed recursively)'
    )
    parser.add_argument(
        '--output',
        help='Output directory for embeddings (default: ~/.copsit/)'
    )
    parser.add_argument(
        '--verify',
        action='store_true',
        help='Verify embeddings after creation'
    )
    
    args = parser.parse_args()
    
    # Validate input path
    input_path = Path(args.learn)
    if not input_path.exists():
        print(f"❌ Error: Path does not exist: {input_path}")
        sys.exit(1)
    
    # Create learning tool
    learning_tool = CopsitLearningTool(output_dir=args.output)
    
    print("🚀 Copsit Learning Tool")
    print(f"📚 Input: {input_path}")
    print(f"💾 Output: {learning_tool.output_dir}")
    
    # Process PDFs
    success = learning_tool.learn_from_path(args.learn)
    
    if not success:
        print("\n❌ Learning process failed")
        sys.exit(1)
    
    # Verify if requested
    if args.verify:
        print("\n🔍 Verifying embeddings...")
        if not learning_tool.verify_embeddings():
            print("❌ Verification failed")
            sys.exit(1)
    
    print("\n✅ Learning tool completed successfully!")
    print("\nNext steps:")
    print("1. Use the main copsit client to connect to Oracle")
    print("2. The embeddings will be automatically loaded for RAG context")
    
    sys.exit(0)


if __name__ == "__main__":
    main()