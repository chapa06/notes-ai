import { User, IUser } from "./User";

export async function getOrCreateUser(
  telegramId: string,
  userData?: Record<string, unknown>
): Promise<IUser | null> {
  if (userData) {
    const setFields: Record<string, unknown> = {};
    const firstName = userData.first_name ?? userData.firstName;
    const lastName = userData.last_name ?? userData.lastName;
    const username = userData.username;
    const photoUrl = userData.photo_url ?? userData.photoUrl;

    if (firstName !== undefined) setFields.firstName = firstName;
    if (lastName !== undefined) setFields.lastName = lastName;
    if (username !== undefined) setFields.username = username;
    if (photoUrl !== undefined) setFields.photoUrl = photoUrl;

    return await User.findOneAndUpdate(
      { telegramId },
      Object.keys(setFields).length > 0 ? { $set: setFields } : { $setOnInsert: { telegramId } },
      { upsert: true, new: true }
    );
  }
  return await User.findOne({ telegramId });
}