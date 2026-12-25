import mongoose, { Schema, Document } from "mongoose";

export interface ICategoryCandidate {
  name: string;
  score: number;
}

export interface INote extends Document {
  content: string;
  topic?: string;
  summary?: string;
  externalId?: string;
  source?: string;
  isArchived: boolean;
  userId: mongoose.Types.ObjectId;
  categoryId: mongoose.Types.ObjectId | null;
  categoryScore?: number | null;
  topCategories?: ICategoryCandidate[];
  createdAt: Date;
  updatedAt: Date;
}

const noteSchema = new Schema<INote>({
  content: { type: String, required: true },
  topic: String,
  summary: String,
  externalId: { type: String, unique: true, sparse: true },
  source: String,
  isArchived: { type: Boolean, default: false },
  userId: { type: Schema.Types.ObjectId, ref: "User", required: true },
  categoryId: { type: Schema.Types.ObjectId, ref: "Category", default: null },
  categoryScore: { type: Number, default: null },
  topCategories: {
    type: [
      {
        _id: false,
        name: { type: String, required: true },
        score: { type: Number, required: true },
      },
    ],
    default: [],
  },
  createdAt: { type: Date, default: Date.now },
  updatedAt: { type: Date, default: Date.now },
});

noteSchema.index({ userId: 1, isArchived: 1, createdAt: -1 });
noteSchema.index({ userId: 1, categoryId: 1, isArchived: 1, createdAt: -1 });

export const Note = mongoose.model<INote>("Note", noteSchema);