import mongoose from "mongoose";

const userSchema = new mongoose.Schema({
  email: { type: String, required: true, unique: true, lowercase: true, trim: true },
  passwordHash: { type: String, required: true },
  createdAt: { type: Date, default: Date.now },
});

const dashboardSchema = new mongoose.Schema({
  userId: { type: String, required: true, index: true },
  name: { type: String, required: true },
  views: { type: [String], default: [] },
  sqlSnippets: { type: [String], default: [] },
  createdAt: { type: Date, default: Date.now },
});

export const UserModel = mongoose.models.User || mongoose.model("User", userSchema);
export const DashboardModel =
  mongoose.models.Dashboard || mongoose.model("Dashboard", dashboardSchema);

/**
 * Storage adapter: uses MongoDB (Mongoose) in production and an isolated
 * in-memory store for unit tests when no MongoDB instance is connected.
 */
export function createMongoStore() {
  return {
    async findUserByEmail(email) {
      const doc = await UserModel.findOne({ email: email.toLowerCase() }).lean();
      return doc ? { id: String(doc._id), email: doc.email, passwordHash: doc.passwordHash } : null;
    },
    async createUser(email, passwordHash) {
      const doc = await UserModel.create({ email: email.toLowerCase(), passwordHash });
      return { id: String(doc._id), email: doc.email, passwordHash: doc.passwordHash };
    },
    async listDashboards(userId) {
      const docs = await DashboardModel.find({ userId }).sort({ createdAt: -1 }).lean();
      return docs.map((d) => ({
        id: String(d._id),
        userId: d.userId,
        name: d.name,
        views: d.views,
        sqlSnippets: d.sqlSnippets,
        createdAt: d.createdAt,
      }));
    },
    async createDashboard(userId, { name, views, sqlSnippets }) {
      const doc = await DashboardModel.create({ userId, name, views, sqlSnippets });
      return {
        id: String(doc._id),
        userId: doc.userId,
        name: doc.name,
        views: doc.views,
        sqlSnippets: doc.sqlSnippets,
        createdAt: doc.createdAt,
      };
    },
    async deleteDashboard(userId, id) {
      const res = await DashboardModel.deleteOne({ _id: id, userId });
      return res.deletedCount > 0;
    },
  };
}

export function createMemoryStore() {
  const users = new Map();
  const dashboards = new Map();
  let seq = 1;
  return {
    async findUserByEmail(email) {
      return users.get(email.toLowerCase()) || null;
    },
    async createUser(email, passwordHash) {
      const key = email.toLowerCase();
      if (users.has(key)) throw new Error("Duplicate email");
      const u = { id: `u_${seq++}`, email: key, passwordHash };
      users.set(key, u);
      return u;
    },
    async listDashboards(userId) {
      return [...dashboards.values()].filter((d) => d.userId === userId);
    },
    async createDashboard(userId, { name, views = [], sqlSnippets = [] }) {
      const d = {
        id: `d_${seq++}`,
        userId,
        name,
        views,
        sqlSnippets,
        createdAt: new Date().toISOString(),
      };
      dashboards.set(d.id, d);
      return d;
    },
    async deleteDashboard(userId, id) {
      const d = dashboards.get(id);
      if (!d || d.userId !== userId) return false;
      dashboards.delete(id);
      return true;
    },
  };
}
